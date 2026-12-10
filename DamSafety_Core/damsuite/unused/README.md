# Quarantined damsuite modules (audit F28)

These modules shipped in DamSafety Core but had no production callers:

- `health.py` — suite readiness checks (superseded by suite windows / suitedata)
- `priority.py` — dam review ranking from suite_home scan rows
- `packdiff.py` — offline-pack change → stale-dam report
- `suitecheck.py` — setup checklist / FILE_ROLES text

Kept here (not on `sys.path` as `damsuite.*`) so the ideas are recoverable. Do not import from plugin code. Re-wire or delete in a follow-up once no one needs the drafts.
