//! Scheduled tasks: cron times in one time zone, each with a function that
//! makes the job to run, and a thread that pushes due jobs to a queue.
//!
//! When the thread was asleep past several times of one task (the machine
//! slept), the task runs once, not once for each time missed.
//!
//! When the clock is more than `CORRECTED` behind the latest time seen, that
//! time is taken for wrong, and each task waits for its first time after the
//! new one. If it's the new time that was wrong, a task may run again when the
//! clock returns. After a smaller step back the tasks wait until the clock is
//! where it was, so that none runs twice. (`cron` draws the line at 3 hours too,
//! but follows a smaller step back for a task that has a `*` for its hour.)

use crate::cron::Cron;
use crate::queue::{Job, Queue};
use datetime::zone::Zone;
use std::sync::{Arc, Condvar, Mutex, PoisonError};
use std::thread::{self, JoinHandle};
use std::time::{Duration, SystemTime, UNIX_EPOCH};

/// How often the thread reads the clock.
const TICK: Duration = Duration::from_secs(1);

/// How far back, in seconds, the clock goes before it counts as corrected.
const CORRECTED: i64 = 3 * 60 * 60;

type Make = Box<dyn Fn() -> Job + Send>;

struct Entry {
    cron: Cron,
    make: Make,
    next: Option<i64>,
}

/// The tasks and when each runs next. `due` is the whole rule, so it can
/// be tested with any clock; `spawn` runs it on a thread.
pub struct Scheduler {
    zone: Zone,
    entries: Vec<Entry>,
    /// The latest time that `add` or `due` was given, since the clock was last
    /// corrected.
    seen: Option<i64>,
}

impl Scheduler {
    pub fn new(zone: Zone) -> Scheduler {
        Scheduler { zone, entries: Vec::new(), seen: None }
    }

    /// Adds a task that first runs at the first time of `cron` after `now`
    /// (seconds since the epoch, on the clock that `due` is given).
    pub fn add(&mut self, cron: Cron, now: i64, make: impl Fn() -> Job + Send + 'static) {
        let next = cron.next_after(now, &self.zone);
        self.seen = self.seen.max(Some(now));
        self.entries.push(Entry { cron, make: Box::new(make), next });
    }

    /// The soonest time a task is due, if any task has one.
    pub fn next(&self) -> Option<i64> {
        self.entries.iter().filter_map(|entry| entry.next).min()
    }

    /// The jobs of every task due at `now`, in the order the tasks were
    /// added. Each due task then waits for its first time after `now`, and so
    /// does every task when `now` is more than `CORRECTED` before a time seen
    /// earlier.
    pub fn due(&mut self, now: i64) -> Vec<Job> {
        let corrected = self.seen.is_some_and(|seen| now < seen.saturating_sub(CORRECTED));
        self.seen = if corrected { Some(now) } else { self.seen.max(Some(now)) };
        let mut jobs = Vec::new();
        for entry in &mut self.entries {
            let due = entry.next.is_some_and(|next| next <= now);
            if due {
                jobs.push((entry.make)());
            }
            if due || corrected {
                entry.next = entry.cron.next_after(now, &self.zone);
            }
        }
        jobs
    }

    /// Runs the scheduler on a thread that pushes due jobs to `queue`,
    /// reading the time from `clock` (seconds since the epoch;
    /// `system_clock` in production). It looks at the clock every second,
    /// so a clock that jumps is followed: forward at once, and back when the
    /// step is a correction (see the module).
    pub fn spawn(mut self, queue: Arc<Queue>, clock: fn() -> i64) -> Running {
        let stop = Arc::new((Mutex::new(false), Condvar::new()));
        let signal = Arc::clone(&stop);
        let thread = thread::spawn(move || {
            let (stopped, wake) = &*signal;
            let mut stopped = stopped.lock().unwrap_or_else(PoisonError::into_inner);
            while !*stopped {
                let now = clock();
                for job in self.due(now) {
                    if queue.push(job).is_err() {
                        return;
                    }
                }
                stopped = wake.wait_timeout(stopped, TICK).unwrap_or_else(PoisonError::into_inner).0;
            }
        });
        Running { stop, thread: Some(thread) }
    }
}

/// The time now, in seconds since the epoch.
pub fn system_clock() -> i64 {
    match SystemTime::now().duration_since(UNIX_EPOCH) {
        Ok(after) => after.as_secs() as i64,
        Err(before) => -(before.duration().as_secs() as i64),
    }
}

/// A scheduler thread. Dropping it stops it.
pub struct Running {
    stop: Arc<(Mutex<bool>, Condvar)>,
    thread: Option<JoinHandle<()>>,
}

impl Running {
    /// Stops the thread and waits for it; jobs it already pushed stay in
    /// the queue.
    pub fn stop(&mut self) {
        *self.stop.0.lock().unwrap_or_else(PoisonError::into_inner) = true;
        self.stop.1.notify_all();
        if let Some(thread) = self.thread.take() {
            let _ = thread.join();
        }
    }
}

impl Drop for Running {
    fn drop(&mut self) {
        self.stop();
    }
}
