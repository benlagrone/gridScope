from __future__ import annotations

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger

from .config import load_config
from .logging_utils import setup_logging
from .pipeline import run_pipeline


def run_scheduled_pipeline(
    config_path: str,
    log_level: str = "INFO",
    state_codes_override: list[str] | None = None,
) -> None:
    config = load_config(config_path)
    logger = setup_logging(log_level)
    if not config.schedule.enabled:
        raise ValueError("Schedule is disabled in config. Set schedule.enabled=true to run scheduler.")

    scheduler = BlockingScheduler(timezone=config.schedule.timezone)
    trigger = CronTrigger.from_crontab(
        config.schedule.cron,
        timezone=config.schedule.timezone,
    )

    scheduler.add_job(
        run_pipeline,
        trigger=trigger,
        kwargs={
            "config_path": config_path,
            "log_level": log_level,
            "state_codes_override": state_codes_override,
        },
        id="data_center_site_scoring",
        max_instances=1,
        coalesce=True,
        replace_existing=True,
    )
    logger.info(
        "Scheduler started: cron='%s' timezone='%s'",
        config.schedule.cron,
        config.schedule.timezone,
    )
    if state_codes_override:
        logger.info(
            "Scheduler state override enabled for states: %s",
            ", ".join(sorted(set(state_codes_override))),
        )
    scheduler.start()
