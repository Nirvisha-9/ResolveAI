"""The two fictional customers: what they sell or move, and how they store it."""

import random
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from psycopg.types.json import Jsonb

from resolveai_sim.pipeline import DayResult, stream


def copy_rows(cursor, target: str, rows) -> None:
    """COPY is far faster than INSERT for tens of thousands of rows."""
    with cursor.copy(f"COPY {target} FROM STDIN") as copy:
        for row in rows:
            copy.write_row(row)


class RetailCo:
    tenant_id = "retailco"
    reporting_table = "orders"
    timezone = "America/New_York"
    renamed_field = ("amount_cents", "total_minor_units")

    WEEKDAY = (1.00, 0.97, 0.98, 1.02, 1.15, 1.30, 1.20)

    def source_records(self, day: date, seed: int) -> list[dict]:
        rng = stream(seed, self.tenant_id, day, "source")
        midnight = datetime.combine(day, time(), ZoneInfo(self.timezone))
        count = round(380 * self.WEEKDAY[day.weekday()] * rng.gauss(1, 0.03))
        return [
            {
                "order_id": f"R{day:%Y%m%d}-{n:05d}",
                "customer_ref": f"C{rng.randint(1, 9000):05d}",
                "order_ts": (midnight + timedelta(seconds=rng.randint(0, 82_000))).isoformat(),
                "status": rng.choices(("completed", "cancelled", "refunded"), (92, 5, 3))[0],
                "amount_cents": round(100 * rng.lognormvariate(4.0, 0.5)),
            }
            for n in range(count)
        ]

    def change_business(self, records: list[dict], severity: float, rng: random.Random) -> list[dict]:
        return [r for r in records if rng.random() >= severity]  # fewer orders were placed

    @staticmethod
    def _run_id(day: date, attempt: int) -> str:
        return f"ing-{day:%Y%m%d}-{attempt:02d}"

    def write(self, cursor, days: list[DayResult]) -> None:
        copy_rows(
            cursor,
            "retailco.orders_landing (batch_date, payload, received_at)",
            ((d.day, Jsonb(r), d.received_at) for d in days for r in d.landing),
        )
        copy_rows(
            cursor,
            "retailco.pipeline_runs (run_id, pipeline_name, batch_date, status, started_at, finished_at,"
            " rows_read, rows_written)",
            (
                (
                    self._run_id(d.day, r.attempt),
                    "orders_nightly",
                    d.day,
                    {"succeeded": "success"}.get(r.status, r.status),
                    r.started_at,
                    r.finished_at,
                    r.rows_in,
                    r.rows_out,
                )
                for d in days
                for r in d.runs
            ),
        )
        copy_rows(
            cursor,
            "retailco.pipeline_logs (run_id, logged_at, level, message)",
            (
                (self._run_id(d.day, r.attempt), log.at, log.level.upper(), log.message)
                for d in days
                for r in d.runs
                for log in r.logs
            ),
        )
        copy_rows(
            cursor,
            "retailco.orders (order_id, customer_ref, order_ts, status, amount_cents, run_id, loaded_at)",
            (
                (
                    x.record["order_id"],
                    x.record["customer_ref"],
                    datetime.fromisoformat(x.record["order_ts"]),
                    x.record["status"],
                    x.record.get("amount_cents"),  # a renamed field becomes NULL here
                    self._run_id(d.day, x.attempt),
                    x.loaded_at,
                )
                for d in days
                for x in d.loaded
            ),
        )


class FleetCo:
    tenant_id = "fleetco"
    reporting_table = "delivery_events"
    timezone = "UTC"
    renamed_field = ("event_type", "status_code")

    WEEKDAY = (1.05, 1.05, 1.05, 1.05, 1.10, 0.70, 0.50)
    DEPOTS = ("north", "south", "east", "west")

    def source_records(self, day: date, seed: int) -> list[dict]:
        rng = stream(seed, self.tenant_id, day, "source")
        midnight = datetime.combine(day, time(), ZoneInfo(self.timezone))
        count = round(500 * self.WEEKDAY[day.weekday()] * rng.gauss(1, 0.03))
        records = []
        for n in range(count):
            ref = f"D{day:%Y%m%d}-{n:05d}"
            depot = rng.choice(self.DEPOTS)
            sent = midnight + timedelta(seconds=rng.randint(18_000, 57_600))
            closed = sent + timedelta(minutes=rng.randint(20, 300))
            outcome = "delivered" if rng.random() < 0.95 else "attempt_failed"
            for suffix, kind, at in (("a", "dispatched", sent), ("b", outcome, closed)):
                records.append(
                    {
                        "event_key": f"{ref}-{suffix}",
                        "delivery_ref": ref,
                        "depot": depot,
                        "event_type": kind,
                        "occurred_at": at.isoformat(),
                    }
                )
        return records

    def change_business(self, records: list[dict], severity: float, rng: random.Random) -> list[dict]:
        # The same deliveries went out, but more of them genuinely failed.
        return [
            {**r, "event_type": "attempt_failed"}
            if r["event_type"] == "delivered" and rng.random() < severity
            else r
            for r in records
        ]

    @staticmethod
    def _job_id(day: date, attempt: int) -> int:
        return int(f"{day:%Y%m%d}{attempt:02d}")

    def write(self, cursor, days: list[DayResult]) -> None:
        copy_rows(
            cursor,
            "fleetco.event_landing (partition_day, payload, received_at)",
            ((d.day, Jsonb(r), d.received_at) for d in days for r in d.landing),
        )
        copy_rows(
            cursor,
            "fleetco.ingest_jobs (job_id, job_name, partition_day, state, start_ts, end_ts,"
            " records_in, records_out)",
            (
                (
                    self._job_id(d.day, r.attempt),
                    "delivery_event_ingest",
                    d.day,
                    r.status.upper(),
                    r.started_at,
                    r.finished_at,
                    r.rows_in,
                    r.rows_out,
                )
                for d in days
                for r in d.runs
            ),
        )
        copy_rows(
            cursor,
            "fleetco.ingest_job_logs (job_id, ts, severity, body)",
            (
                (self._job_id(d.day, r.attempt), log.at, log.level.upper(), log.message)
                for d in days
                for r in d.runs
                for log in r.logs
            ),
        )
        copy_rows(
            cursor,
            "fleetco.delivery_events (event_key, delivery_ref, depot, event_type, occurred_at,"
            " partition_day, job_id, ingested_at)",
            (
                (
                    x.record["event_key"],
                    x.record["delivery_ref"],
                    x.record["depot"],
                    x.record.get("event_type"),
                    datetime.fromisoformat(x.record["occurred_at"]),
                    d.day,
                    self._job_id(d.day, x.attempt),
                    x.loaded_at,
                )
                for d in days
                for x in d.loaded
            ),
        )


WORLDS = {world.tenant_id: world for world in (RetailCo(), FleetCo())}
