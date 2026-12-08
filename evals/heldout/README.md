# Frozen held-out set

The 30 records in `cases.json` and the expectations and supporting evidence notes in `labels.json` were frozen before V3 implementation and evaluation. `manifest.json` lists SHA-256 digests. The host loader verifies the applicable digest before it reads either file. The Compose image excludes this entire directory and the loader. The seed stream transfers only records from `cases.json` into a separate PostgreSQL volume. It never includes expected categories, health labels, or supporting-evidence notes from the labels file.

Cases cover alternative phrasings of commitments, independent simultaneous blockers, pauses, misleading statements, disputed or ambiguous times and statuses, changes in requirements, scheduled jobs with old stage dates, missing observations, and in-record instructions that try to change agent behavior. Case IDs are in labels and seeding data solely for reproducibility. The model receives ordinary job UUIDs and records through the same tenant-scoped read tools as development jobs.

The records and labels were authored and cross-checked in this implementation session. There was no external human label review. The data should be treated as a small synthetic benchmark. If these outcomes guide tuning, archive these cases as development evidence and freeze a new, untouched set for comparative evaluation.
