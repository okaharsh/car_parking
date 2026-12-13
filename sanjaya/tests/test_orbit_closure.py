import math
from datetime import datetime, timedelta

from sgp4.api import Satrec, jday
from sgp4.omm import initialize

from backend.orbital.propagator import load_catalogue, parse_epoch


MU_KM3_S2 = 398600.4418


def _propagate_teme(satrec: Satrec, timestamp: datetime):
    jd, fr = jday(
        timestamp.year,
        timestamp.month,
        timestamp.day,
        timestamp.hour,
        timestamp.minute,
        timestamp.second + timestamp.microsecond / 1_000_000.0,
    )
    err, p, v = satrec.sgp4(jd, fr)
    assert err == 0
    return p, v


def test_one_revolution_inertial_teme_closure_across_catalogue_samples():
    """Verify 1-revolution SGP4 TEME trajectory closes within physical J2/drag bounds."""
    records = load_catalogue()
    target_norads = {25544, 48274, 50032, 29781, 33773}
    selected = [r for r in records if int(r["NORAD_CAT_ID"]) in target_norads]
    assert len(selected) == len(target_norads)

    for record in selected:
        fields = {k: str(v) for k, v in record.items()}
        satrec = Satrec()
        initialize(satrec, fields)

        t0 = parse_epoch(record["EPOCH"])
        period_s = 86400.0 / float(record["MEAN_MOTION"])
        p0, v0 = _propagate_teme(satrec, t0)
        p_end, _ = _propagate_teme(satrec, t0 + timedelta(seconds=period_s))

        # Vis-viva period cross-check
        r0 = math.sqrt(sum(c * c for c in p0))
        v0_sq = sum(c * c for c in v0)
        a = 1.0 / (2.0 / r0 - v0_sq / MU_KM3_S2)
        t_vis = 2.0 * math.pi * math.sqrt(a**3 / MU_KM3_S2)
        assert abs(t_vis - period_s) < 30.0

        # Physical J2 + drag 1-revolution non-closure in TEME is < 60 km (vs > 2,500 km in Earth-fixed)
        separation_km = math.sqrt(sum((a_i - b_i) ** 2 for a_i, b_i in zip(p0, p_end)))
        assert separation_km < 60.0
        assert r0 > 6371.0
