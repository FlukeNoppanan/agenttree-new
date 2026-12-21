"""Rolling local quota accounting for one admission scope."""
from collections import deque, OrderedDict
from dataclasses import dataclass, field
from math import floor


@dataclass
class Reservation:
    request_id: str | None
    at: float
    total: int
    uncached: int
    day: list[int] | None = None


@dataclass
class TrafficLedger:
    minute: deque[Reservation] = field(default_factory=deque)
    days: OrderedDict[int, list[int]] = field(default_factory=OrderedDict)
    last: float | None = None
    burst_next: float = 0.0

    def expire(self, now: float) -> None:
        while self.minute and self.minute[0].at + 60 <= now:
            self.minute.popleft()
        while self.days and (next(iter(self.days)) + 1) * 60 + 86400 <= now:
            self.days.popitem(last=False)

    def delay(self, now, policy, total, uncached, *, reserved_ratio: float = 0.0):
        self.expire(now)
        delay = max(0.0, self.last + policy.interval_seconds - now) if self.last is not None else 0.0
        if policy.rpm and policy.burst:
            delay = max(delay, self.burst_next - (policy.burst - 1) * 60 / policy.rpm - now)
        if len(self.minute) >= 6000:
            delay = max(delay, self.minute[0].at + 60 - now)
        minute = [(item.at + 60, (1, item.total, item.uncached)) for item in self.minute]
        hour = [((bucket + 1) * 60 + 3600, amounts) for bucket, amounts in self.days.items()
                if (bucket + 1) * 60 + 3600 > now] if policy.rph or policy.tph else []
        day = [((bucket + 1) * 60 + 86400, amounts) for bucket, amounts in self.days.items()]
        for window_idx, (entries, limits) in enumerate((
            (minute, (policy.rpm, policy.tpm, policy.uncached_tpm)),
            (hour, (policy.rph, policy.tph, 0)),
            (day, (policy.rpd, policy.tpd, policy.uncached_tpd)),
        )):
            for index, limit in enumerate(limits):
                if not limit:
                    continue
                needed = (1, total, uncached)[index]
                if needed > limit:
                    return delay, ("requests", "total_tokens", "uncached_tokens")[index], limit, needed
                effective_limit = limit
                if reserved_ratio > 0 and window_idx == 0 and index in (1, 2):
                    soft = max(1, int(limit * (1.0 - reserved_ratio)))
                    if needed <= soft:
                        effective_limit = soft
                excess = sum(amounts[index] for _, amounts in entries) + needed - effective_limit
                if excess > 0:
                    for reset, amounts in entries:
                        excess -= amounts[index]
                        if excess <= 0:
                            delay = max(delay, reset - now)
                            break
        return delay, None, 0, 0

    def record(self, now, policy, request_id, total, uncached):
        self.last = now
        if policy.rpm and policy.burst:
            self.burst_next = max(now, self.burst_next) + 60 / policy.rpm
        bucket = None
        if policy.rph or policy.tph or policy.rpd or policy.tpd or policy.uncached_tpd or self.days:
            bucket = self.days.setdefault(floor(now / 60), [0, 0, 0])
            bucket[0] += 1
            bucket[1] += total
            bucket[2] += uncached
        reservation = Reservation(request_id, now, total, uncached, bucket)
        self.minute.append(reservation)
        return reservation

    @staticmethod
    def reconcile(item, total, uncached):
        if item.day is not None:
            if total is not None:
                item.day[1] += total - item.total
            if uncached is not None:
                item.day[2] += uncached - item.uncached
        if total is not None:
            item.total = total
        if uncached is not None:
            item.uncached = uncached
