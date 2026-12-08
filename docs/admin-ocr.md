# Admin OCR review

The admin dialog separates the original image (zoom, pan and optional rectangle selection) from the full-width comparison table. Run OCR automatically opens the comparison tab. Scores are engine recognition scores (capped conservatively for geometry-only issue-place/date candidates), not calibrated authenticity probabilities. Unreadable or conflicting readings require manual review; a text mismatch is not proof of forgery. The original photo and submitted form are not modified by OCR.

## Optional local RapidOCR engine

The admin workflow prefers RapidOCR PP-OCRv6 via ONNX Runtime if its separate Python environment exists. Tesseract remains the fallback and the intake workflow is unchanged in its engine choice. The separate environment avoids conflicts between the main app's headless OpenCV and RapidOCR's OpenCV dependency.

On Windows, from the repository root with the existing main .venv:

```powershell
uv venv .venv/rapidocr --python 3.12
uv pip install --python .venv/rapidocr/Scripts/python.exe rapidocr==3.9.0 onnxruntime==1.32.0 opencv-python==4.14.0.94
```

Set EUROID_RAPIDOCR_PYTHON to the absolute path of the optional interpreter if installed elsewhere. Install and verify the bundled models before handling sensitive photos. Inference takes place on the local machine; the adapter passes PNG data to the local child process and returns JSON text boxes. No online OCR endpoint is used. The adapter has a bounded timeout; model files are not committed.

## Review behavior

OCR first reads independently of submitted fields. It groups separate text boxes by vertical alignment, recognizes known field labels and normalizes limited formatting differences. It does not correct personal values using form inputs. Optional fields are always attempted: a reliably read but unsubmitted value is stored in OCR results as `Read by OCR only`, not as a match or a submitted value. Low-confidence or conflicting candidates remain available for manual review. The address field treats differences limited to spaces and dots between letters as `Match (format only)` and preserves numeric separators, raw readings and submitted values. A period is not required in the intake form. Conflicting readings are left for manual review. The admin must make and record a separate decision; OCR does not approve an identity document.

In Document Consistency, a complete province, regency or city, district, and village chain passes when it matches exactly one path in the bundled administrative reference. Reliable OCR can supply an unreadable address level. The result lists any OCR-only levels, with the original form values preserved. Missing or ambiguous paths require manual review. A mismatch based on an OCR-only level requires confirmation on the card.

In OCR Comparison, a reliable OCR-only field shows a green `Accepted OCR reading` status. This confirms the reading from the photo. The submitted value stays separate, and missing optional fields are informational. Run OCR on the saved photo to update the field scores in older reports.

Use a clearly photographed card with all corners visible. If automatic recognition fails, use Document Preview > Select card area for OCR, drag around the card and run again. Clear selection to return to automatic processing.

## Field-level evidence

The expanded pilot profile includes four additional optional printed fields: blood group, religion, nationality and validity. Existing submissions do not need migration: absent optional keys are treated as not supplied, and OCR results are stored separately. Blank or unreadable fields are never inferred from other values. Use this feature only with appropriately authorized documents; the additional fields include sensitive personal information.

Occupation readings with identical letters but different spaces share a comparison key, while their original OCR readings remain available. The comparison table displays two decimal places and provides a reason for uncertain outcomes. Select a row and click View selected field, or double-click the row, to inspect the original candidate readings, engine scores and available original-image crops. A geometry-only issue-place/date pair is explicitly a manual-review candidate; the original engine score is preserved independently of the conservative decision score. Source coordinates are unavailable for some perspective-transformed Tesseract passes and for old OCR results; rerun OCR to collect evidence. For a combined OCR box, the crop may include adjacent text.

## Recognition versus field decision score

OCR Confidence displays the available raw engine recognition score for the selected reading. Field score displays the conservative decision score used by the comparison rules; it is not a separate calibrated probability of field assignment. For unlabelled layout candidates the decision score remains capped at 84. Dates and lifetime validity have a standardized display value while the raw OCR reading remains unchanged in evidence. A detected blood-group label without a recognized value is shown as No value detected when the user supplied no value; this does not establish that the printed field is blank. A supplied value without a readable counterpart still requires manual review. The validity extractor can associate a unique nearby value with its recognized label; ambiguous candidate values are not selected by proximity alone. Older OCR results may lack separate recognition scores and can be rerun to collect them.

## OCR-first intake

The intake wizard now selects the document, loads and confirms the photo, runs independent local OCR, opens an editable review form and then requires explicit confirmation before submission. A missing or uncertain reading is never invented; a reviewer can edit a suggestion, clear an optional value, or mark a field Not printed or Unreadable. Replacing/removing a photo invalidates the cached extraction. Navigating back with the same image preserves edits. Submitted values and the original OCR candidates, scores, source hash, and per-field edit indicators are stored separately. Confirmed submissions remain Pending review even when OCR and user values disagree; the independent administrator decision remains necessary. The admin source selector switches between submission OCR and an independent admin rerun without overwriting either. Legacy returned cases remain resumable and revision history is preserved. The pilot is intended for authorized synthetic test cases and should not be deployed for real identity data without proper privacy, access and retention controls.


## Layout-aware field assignment

OCR row parsing separates distant horizontal text groups after a labelled value has been located. For RapidOCR, a unique unlabelled issue-place/date pair is located independently and its source boxes are reserved before labelled rows are parsed, so they cannot also be appended to occupation or nationality in that pass. A clearly read pair can be accepted when the place name is in the regency/city reference and the issue date falls between the reliably read birth date and today. A pair without that support remains a manual-review candidate. Tesseract uses available word coordinates to split distant groups even when the transform to the original image is unavailable; local coordinates are never exposed as original-image crops. Invalid nationality strings and date-contaminated occupation values are retained as rejected evidence rather than accepted or silently truncated. A second independently observed name spelling with different spaces can be suggested for manual review when all non-space characters agree; spaces are never fabricated. These layout rules are heuristic and do not establish document authenticity.


## Local word segmentation

For name and occupation readings with an available original-image bounding box, the OCR pipeline rereads a padded, upscaled local text crop using Tesseract single-line mode and two image preparations. Word ordering uses the engine's coordinates. A spacing suggestion requires agreement on every non-space character, preserves previously observed boundaries, and is never invented from a dictionary or submitted form. A local suggestion may be retained at a recognition score of 70 or higher, but the existing decision thresholds remain unchanged. Conflicting name spacing still requires manual review; inconsistent occupation boundaries are not combined into an unobserved spelling. The raw readings, localized crop and engine scores are retained as evidence. The OCR progress bar includes this stage. This is a best-effort refinement, not a guarantee of recovery of spaces on every image.


## Compact intake review layout

The editable intake uses a resizable split view with the original image, zoom/pan and Fit controls fixed beside the scrollable fields. Compact per-field status labels show recognition scores when available, manual-review warnings, or no detected value. The final review shows a read-only table with the user's final values and edit/review status, and the explicit confirmation remains visible outside the table. The localized name recheck now tries native resolution as well as enlarged grayscale, contrast, color-channel illumination normalization and thresholding when the first passes recover no additional boundary. No character changes are accepted from these spacing-only passes.
