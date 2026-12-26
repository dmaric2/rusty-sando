use std::{env, path::PathBuf, time::Duration};
use thiserror::Error;
use url::Url;

#[derive(Debug, Error)]
pub enum ConfigError {
    #[error("usage: rusty-sando replay [FILE] | monitor [--once]")]
    Usage,
    #[error("missing or invalid {0}")]
    Field(&'static str),
}

pub enum Mode {
    Monitor(Box<Monitor>),
    Replay(Option<PathBuf>),
}

pub struct Monitor {
    pub chain: u64,
    pub endpoint: Url,
    pub heads: Option<Url>,
    pub directory: PathBuf,
    pub period: Duration,
    pub deadline: Duration,
    pub freshness: u64,
    pub retries: u8,
    pub batch: usize,
    pub retention: usize,
    pub once: bool,
}

fn number<T: std::str::FromStr + PartialOrd>(
    key: &'static str,
    default: T,
    min: T,
    max: T,
) -> Result<T, ConfigError> {
    match env::var(key) {
        Ok(value) => value
            .parse()
            .ok()
            .filter(|n| *n >= min && *n <= max)
            .ok_or(ConfigError::Field(key)),
        Err(env::VarError::NotPresent) => Ok(default),
        _ => Err(ConfigError::Field(key)),
    }
}

fn endpoint(key: &'static str, schemes: [&str; 2]) -> Result<Url, ConfigError> {
    let url = env::var(key)
        .ok()
        .and_then(|s| Url::parse(&s).ok())
        .ok_or(ConfigError::Field(key))?;
    let local = matches!(url.host_str(), Some("localhost" | "127.0.0.1" | "[::1]"));
    if !(url.scheme() == schemes[0] || local && url.scheme() == schemes[1])
        || !url.has_host()
        || url.fragment().is_some()
        || !url.username().is_empty()
        || url.password().is_some()
        || url.port() == Some(0)
    {
        return Err(ConfigError::Field(key));
    }
    Ok(url)
}

pub fn load() -> Result<Mode, ConfigError> {
    let mut args = env::args_os().skip(1);
    let first = args.next();
    let second = args.next();
    if args.next().is_some() {
        return Err(ConfigError::Usage);
    }
    match first.as_deref().and_then(|a| a.to_str()) {
        Some("replay") => Ok(Mode::Replay(
            second
                .or_else(|| env::var_os("REPLAY_FILE"))
                .map(PathBuf::from),
        )),
        Some("monitor") if second.as_ref().is_none_or(|a| a == "--once") => {
            let endpoint_url = endpoint("RPC_URL", ["https", "http"])?;
            let heads = env::var_os("HEADS_URL")
                .map(|_| endpoint("HEADS_URL", ["wss", "ws"]))
                .transpose()?;
            if heads
                .as_ref()
                .is_some_and(|h| h.host_str() != endpoint_url.host_str())
                || second.is_some() && heads.is_some()
            {
                return Err(ConfigError::Field("HEADS_URL"));
            }
            let directory =
                PathBuf::from(env::var_os("STATE_DIR").unwrap_or_else(|| "state".into()));
            if directory.as_os_str().is_empty() {
                return Err(ConfigError::Field("STATE_DIR"));
            }
            Ok(Mode::Monitor(Box::new(Monitor {
                chain: number("CHAIN_ID", 1, 1, 1)?,
                endpoint: endpoint_url,
                heads,
                directory,
                period: Duration::from_secs(number("POLL_SECS", 12, 1, 300)?),
                deadline: Duration::from_millis(number("TIMEOUT_MS", 10000, 50, 60000)?),
                freshness: number("FRESHNESS_SECS", 1800, 1, 86400)?,
                retries: number("RETRIES", 2, 0, 3)?,
                batch: number("BATCH", 8, 1, 64)?,
                retention: number("RETENTION", 96, 2, 256)?,
                once: second.is_some(),
            })))
        }
        _ => Err(ConfigError::Usage),
    }
}
