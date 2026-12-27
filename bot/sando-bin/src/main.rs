mod config;
use artemis_core::{
    collectors::block_collector::{ReadError, Reader},
    engine::{self, EngineError, Wake},
};
use config::{ConfigError, Mode, Monitor};
use std::{
    fs::File,
    io::{Read, Write},
    path::PathBuf,
    process::ExitCode,
    time::{Duration, SystemTime, UNIX_EPOCH},
};
use strategy::{
    managers::block_manager::{MonitorError, Progress, Store},
    simulator::{ReplayError, replay},
};
use thiserror::Error;
use tokio::{sync::broadcast, time::interval};
use tracing::{error, info, warn};
use tracing_subscriber::{Layer, filter::Targets, layer::SubscriberExt, util::SubscriberInitExt};

#[derive(Debug, Error)]
enum AppError {
    #[error(transparent)]
    Config(#[from] ConfigError),
    #[error(transparent)]
    Engine(#[from] EngineError),
    #[error(transparent)]
    Monitor(#[from] MonitorError),
    #[error(transparent)]
    Reader(#[from] ReadError),
    #[error(transparent)]
    Replay(#[from] ReplayError),
    #[error("REPLAY_FILE is unreadable or larger than 2 MiB")]
    Input,
    #[error("replay worker stopped unexpectedly")]
    Worker,
    #[error("signal handler unavailable")]
    Signal,
    #[error("monitor interval is incomplete or stale")]
    Incomplete,
    #[error("report output failed")]
    Output,
}

#[tokio::main(worker_threads = 2)]
async fn main() -> ExitCode {
    // Whitelist our own static diagnostics. Provider and HTTP errors can contain credentials.
    let targets = Targets::new()
        .with_target("rusty_sando", tracing::Level::INFO)
        .with_target("artemis_core", tracing::Level::INFO);
    tracing_subscriber::registry()
        .with(
            tracing_subscriber::fmt::layer()
                .json()
                .with_writer(std::io::stderr)
                .with_filter(targets),
        )
        .init();
    match run().await {
        Ok(()) => ExitCode::SUCCESS,
        Err(e) => {
            let unsupported = matches!(e, AppError::Replay(ReplayError::Unsupported));
            let incomplete = matches!(e, AppError::Replay(_) | AppError::Input) && !unsupported;
            error!(error = %e, ready = false, unsupported_replays = u8::from(unsupported),
                incomplete_replays = u8::from(incomplete), "stopped");
            ExitCode::FAILURE
        }
    }
}

async fn run() -> Result<(), AppError> {
    match config::load()? {
        Mode::Replay(path) => {
            let report = tokio::task::spawn_blocking(move || local_replay(path))
                .await
                .map_err(|_| AppError::Worker)??;
            print_report(&report)
        }
        Mode::Monitor(options) => {
            let (sender, queue) = broadcast::channel(2);
            let collector = engine::collect(
                sender,
                options.heads.clone(),
                options.period,
                options.deadline,
            );
            engine::supervise(collector, monitor(*options, queue), shutdown()).await
        }
    }
}

fn print_report(report: &str) -> Result<(), AppError> {
    writeln!(std::io::stdout().lock(), "{report}").map_err(|_| AppError::Output)
}

fn local_replay(path: Option<PathBuf>) -> Result<String, AppError> {
    const MAX: u64 = 2 * 1024 * 1024;
    let mut record = Vec::new();
    let input = match path {
        None => include_bytes!("../../../fixtures/transfer.json").as_slice(),
        Some(path) => {
            let file = File::open(path).map_err(|_| AppError::Input)?;
            if !file.metadata().is_ok_and(|m| m.is_file() && m.len() <= MAX) {
                return Err(AppError::Input);
            }
            file.take(MAX + 1)
                .read_to_end(&mut record)
                .map_err(|_| AppError::Input)?;
            if record.len() as u64 > MAX {
                return Err(AppError::Input);
            }
            &record
        }
    };
    serde_json::to_string(&replay(input)?).map_err(|_| AppError::Output)
}

async fn shutdown() -> Result<(), AppError> {
    #[cfg(unix)]
    {
        use tokio::signal::unix::{SignalKind, signal};
        let mut term = signal(SignalKind::terminate()).map_err(|_| AppError::Signal)?;
        tokio::select! {
            _ = term.recv() => Ok(()),
            result = tokio::signal::ctrl_c() => result.map_err(|_|AppError::Signal),
        }
    }
    #[cfg(not(unix))]
    tokio::signal::ctrl_c().await.map_err(|_| AppError::Signal)
}

#[derive(Default)]
struct Health {
    timestamp: Option<u64>,
    lag: u64,
    gaps: u64,
    reorgs: u64,
    failures: u64,
    retries: u64,
    requests: u64,
    recovering: bool,
}

impl Health {
    fn ready(&self, now: u64, limit: u64) -> bool {
        !self.recovering
            && self.lag == 0
            && self
                .timestamp
                .is_some_and(|ts| ts <= now.saturating_add(12) && now.saturating_sub(ts) < limit)
    }

    fn emit(&self, limit: u64, depth: usize) -> bool {
        let now = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap_or_default()
            .as_secs();
        let ready = self.ready(now, limit);
        info!(
            live = true,
            ready,
            confirmed_lag = self.lag,
            queue_depth = depth,
            retries = self.retries,
            requests = self.requests,
            report_failures = self.failures,
            reorgs = self.reorgs,
            gaps = self.gaps,
            "health"
        );
        ready
    }

    fn update(&mut self, progress: &Progress) {
        self.lag = progress.safe.saturating_sub(progress.tip.number);
        self.timestamp = Some(progress.tip.timestamp);
        self.reorgs += u64::from(progress.orphaned != 0);
        self.recovering = self.lag > 0;
    }
}

async fn monitor(options: Monitor, mut queue: engine::Queue) -> Result<(), AppError> {
    let mut reader = Reader::new(options.endpoint, options.deadline, options.retries)?;
    let mut store = Store::open(&options.directory, options.chain)?;
    let mut health = Health::default();
    let mut heartbeat = interval(Duration::from_secs(1));
    loop {
        let wake = tokio::select! {
            result = engine::receive(&mut queue) => result?,
            _ = heartbeat.tick() => { health.emit(options.freshness,queue.len()); continue; }
        };
        if wake == Wake::Gap {
            health.gaps += 1;
            health.recovering = true;
            warn!(
                ready = false,
                "missed notifications, checking canonical history"
            );
        }
        reader.begin_interval(512);
        let result = {
            let work = store.reconcile(&mut reader, options.batch, options.retention);
            tokio::pin!(work);
            loop {
                tokio::select! {
                    result = &mut work => break result,
                    _ = heartbeat.tick() => { health.emit(options.freshness,queue.len()); }
                }
            }
        };
        health.retries = reader.retries;
        health.requests = reader.requests;
        match result {
            Ok(progress) => {
                health.update(&progress);
                let ready = health.emit(options.freshness, queue.len());
                if progress.malformed_logs > 0 {
                    warn!(
                        malformed_logs = progress.malformed_logs,
                        "malformed confirmed events"
                    );
                }
                print_report(&serde_json::to_string(&progress).map_err(|_| AppError::Output)?)?;
                if options.once {
                    return if ready {
                        Ok(())
                    } else {
                        Err(AppError::Incomplete)
                    };
                }
            }
            Err(e) => {
                health.failures += 1;
                health.recovering = true;
                health.emit(options.freshness, queue.len());
                if !options.once
                    && health.timestamp.is_some()
                    && (matches!(&e, MonitorError::Read(error) if error.transient())
                        || matches!(e, MonitorError::Stale))
                {
                    warn!(error = %e, ready = false, "interval incomplete, retaining last snapshot");
                } else {
                    return Err(e.into());
                }
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn freshness_requires_reconciliation() {
        let mut health = Health {
            timestamp: Some(100),
            ..Health::default()
        };
        assert!(health.ready(109, 10));
        assert!(!health.ready(110, 10));
        health.recovering = true;
        health.timestamp = Some(110);
        assert!(!health.ready(110, 10));
        health.recovering = false;
        health.lag = 1;
        assert!(!health.ready(110, 10));
    }
}
