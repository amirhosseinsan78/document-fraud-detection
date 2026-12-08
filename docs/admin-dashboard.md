# Admin dashboard V2

The admin queue shows workflow counts and supports filtering by recorded case status and case ID. Counts and filters refer to the same latest-100-submissions snapshot, not the entire database. A refresh reloads that snapshot, and failed refreshes clear stale rows and counts. Filtering does not change any case record.

The Evidence Overview tab summarizes local section marks and provides an Inspect first flagged section action. Navigation prioritizes existing discrepancy marks, then review marks, then informational or unchecked sections in tab order. These counts are not independent evidence counts, calibrated risk, or an authenticity rating. The authorized issuer check remains unavailable and is not counted among local section marks.

Decisions remain explicit administrator actions. No new decision rules, model thresholds, external service or database schema are introduced. The desktop views are tested using synthetic cases; a manual visual review on the target display remains advisable.
