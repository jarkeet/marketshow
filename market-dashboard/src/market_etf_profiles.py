"""Comparable ETF turnover calculated from the same complete five-minute intervals."""
from collections import defaultdict
from datetime import date, timedelta
import math
from statistics import median

# Omit the first morning bar, which can include opening auction prints.
SESSION_ENDS = tuple(range(580, 691, 5)) + tuple(range(785, 896, 5))
SPARK_ENDS = set(SESSION_ENDS) - {785}
LOOKBACK_DAYS = 140


def aligned_windows(db, start_day, end_day, window, codes):
    placeholders = ",".join("?" for _ in codes)
    return db.execute(f"""
        SELECT day, code, (minute+4)/5*5 AS ending, sum(amount) AS amount,
               max(CASE WHEN minute % 5=0 THEN price END) AS price
        FROM bars WHERE span=1 AND day BETWEEN ? AND ? AND minute<=?
          AND (minute BETWEEN 576 AND 690 OR minute BETWEEN 781 AND 895) AND code IN ({placeholders})
        GROUP BY day,code,ending HAVING count(*)=5
    """, (start_day, end_day, window, *codes))


def archive_minutes(db, first, last, codes):
    rows = [(5, r["day"], r["ending"], r["code"], r["amount"], r["price"], "tencent_5m_archive")
            for r in aligned_windows(db, first, last, 895, codes)]
    db.executemany("INSERT OR IGNORE INTO bars VALUES (?,?,?,?,?,?,?)", rows)


class TurnoverProfiles:
    def __init__(self, db, day, minute, codes, *, minimum, limit):
        self.minimum = minimum
        self.ends = {end for end in SESSION_ENDS if end <= minute}
        self.current = defaultdict(dict)
        self.prices = defaultdict(dict)
        self.history = defaultdict(lambda: defaultdict(dict))
        oldest = (date.fromisoformat(day) - timedelta(days=LOOKBACK_DAYS)).isoformat()
        placeholders = ",".join("?" for _ in codes)
        for row in db.execute(f"""
            SELECT day,code,minute,amount,price FROM bars
            WHERE span=5 AND day BETWEEN ? AND ? AND code IN ({placeholders}) ORDER BY day DESC
        """, (oldest, day, *codes)):
            if row["day"] == day:
                if row["minute"] in self.ends:
                    self.current[row["code"]][row["minute"]] = row["amount"]
                    self.prices[row["code"]][row["minute"]] = row["price"]
            elif row["day"] in self.history or len(self.history) < limit:
                self.history[row["day"]][row["code"]][row["minute"]] = row["amount"]
        for row in aligned_windows(db, day, day, minute, codes):
            self.current[row["code"]][row["ending"]] = row["amount"]
            self.prices[row["code"]][row["ending"]] = row["price"]

    def common(self, codes):
        return self.ends.intersection(*(self.current.get(code, {}) for code in codes))

    def matching_sessions(self, codes, ends):
        return {day: session for day, session in self.history.items()
                if all(ends <= session.get(code, {}).keys() for code in codes)}

    def measure(self, codes):
        ends = self.common(codes)
        if not codes or len(ends) < max(2, math.ceil(.8 * len(self.ends))):
            return {}
        sessions = self.matching_sessions(codes, ends)
        observations = [sum(session[code][end] for code in codes for end in ends) for session in sessions.values()]
        baseline = median(observations) if len(observations) >= self.minimum else None
        total = sum(self.current[code][end] for code in codes for end in ends)
        return {
            "multiple": round(total / baseline, 2) if baseline else None,
            "baseline": baseline, "comparableAmount": total, "baselineDays": len(observations),
            "comparableThrough": f"{max(ends)//60:02d}:{max(ends)%60:02d}",
            "matchedMinutes": len(ends) * 5,
        }

    def spark(self, code):
        days = [(day, sum(buckets[end] for end in SPARK_ENDS) if SPARK_ENDS <= buckets.keys() else None)
                for day, session in list(self.history.items())[:30] for buckets in (session.get(code, {}),)]
        return list(reversed(days)) if any(amount is not None for _, amount in days) else []
