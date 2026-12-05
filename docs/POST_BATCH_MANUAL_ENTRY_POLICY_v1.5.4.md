# Deferred Manual Entry Policy — v1.5.4

## Decision

Articles that cannot be completed by the automated workflow are **not manually entered during batch processing**. They are retained in a dedicated queue and entered in full by a human reviewer only after the complete automated article batch has finished.

## Queue

The batch process maintains:

- `data/review_queue/review_queue.csv`: existing diagnostic/review queue.
- `data/review_queue/manual_entry_queue.csv`: deferred whole-article manual-entry queue.

The manual-entry queue is a tracking/reporting artifact only. This release does not add a manual-entry form, does not write any rows to the workbook, and does not start manual entry during automated processing.

## Inclusion rules

Add an article to the deferred manual-entry queue when its final processing status is:

- `REVIEW_REQUIRED`: a hard scope, semantic, structural, completeness, or evidence gate did not pass.
- `FAILED`: extraction or a required processing dependency failed.

Do not add:

- `OUT_OF_SCOPE`: the article is outside the target study scope.
- `AUTO_IMPORT_ELIGIBLE_WITH_REVIEW_NOTES_NOT_IMPORTED`: eligible records with limited treatment-field review notes; these are not full-article manual-entry cases.
- `AUTO_IMPORT_ELIGIBLE_NOT_IMPORTED`: eligible draft-only records.

## Queue fields

The CSV records the Study_ID, article title, DOI, processing status, reason, draft path, raw-response path (when available), and finish reason. Each record is marked `PENDING_AFTER_BATCH` with timing `AFTER_ALL_ARTICLES_PROCESSED`.

Records are upserted by Study_ID to avoid duplicates. After a human reviewer has entered the complete article into the workbook, the queue item is cleared on the next batch startup when that Study_ID is detected in `Exposure_Groups`.

## Safety

- The queue never authorizes an Excel import.
- No partial species output is silently treated as a complete article.
- Source values and evidence are preserved in draft/log artifacts.
- The automated batch does not repeatedly retry review-queue articles unless an operator explicitly invokes a retry option.
- Manual entry is deferred until the full automated batch is complete.
