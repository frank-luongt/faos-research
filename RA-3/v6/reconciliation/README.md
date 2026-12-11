# RA-3 H8 · Reconciling independent worksheets

Use the local coordinator report to compare independent returns with the draft key for 29 November 2026. Record the eventual item decisions in the private adjudication ledger. Both belong in the coordinator folder. Reviewers receive the existing blinded handoff.

## 1. Register each return

1. In the private coordinator tracker, use the assignment ID, reviewer ID and exact blind item IDs from the **Assignments** tab. Use a distinct assignment ID for a second reader on the same items.
2. Save each received workbook locally with a distinct filename, including each revision. Preserve the original attachment. Record a row in **Returns** with assignment ID, reviewer ID, received date and file path. Relative paths start in the coordinator folder. For example, a file inside its `returns` subfolder can be logged as `returns/H8-R01-v1.xlsx`. A local absolute path also works.
3. Use the existing version, reviewed IDs, missing IDs, intake outcome and notes fields as applicable. Use blind IDs for scope. Append revisions in receipt order, including same-day revisions. Keep the file and tracker row for each earlier version.

## 2. Generate the comparison

From the repository root, use Python 3.11+ with the RA-3 requirements installed. Pass the local coordinator folder that contains `H8-coordinator-tracker.xlsx` and `preparation-validation.json`. The preparation receipt identifies the blinded template and the key by relative path from the handoff root and by SHA-256. Keep that folder and its parent handoff outside the checkout.

```sh
python3 RA-3/v6/reconciliation/reconcile.py "/path/to/private/handoff/coordinator"
```

Open `reconciliation/H8-reconciliation.html` inside that coordinator folder. The assignment table shows missing IDs. The return history identifies the worksheet version, receipt row and SHA-256 fingerprint. Expand an item to see both choices, the effective date, reviewer citations and rationale, draft sources, probe assessment and reviewer attribution.

- **Intake holds.** Check the file path, assignment and identity, then inspect the cited structural issue. Unknown or duplicate IDs, changed question text, reordered options, and formula or error cells in the response area invalidate that submission. A held latest submission suspends comparisons for its assignment. Its receipt date still counts. An earlier-dated revision cannot clear the hold. Fix a log error or request a corrected workbook and rerun. A copy of the same file attributed to two reviewers is held for both.
- **Partial and revised returns.** A reviewed subset can be processed. The report counts a row containing any response as a row with entries and flags its missing fields separately. It excludes responses outside the assigned scope. The latest distinct valid workbook for an assignment supplies its active snapshot. An earlier response omitted from a revision is marked for follow-up. If a reviewer sends a supplement intended to preserve earlier responses, retain both files and seek a consolidated return before treating the revision as complete. Exact duplicate files on the same assignment add no evidence.
- **Reading warnings.** Exit code 0 means the report was built without intake warnings. Item-level disagreements may still appear. Code 2 means the report was built with intake warnings or holds. A fatal input error exits with code 1 and leaves the preceding report in place. The report fingerprints the tracker, blinded template and answer key so you can identify its inputs.

## 3. Adjudicate each item

1. Compare each reviewer's current choice, immediately preceding choice and change date with the draft and with any other independently attributed response. Check disagreements even when only the prior choice differs. For dates, native Excel dates, ISO dates and English month-name dates compare directly. Ambiguous date text stays visible for review.
2. Read the primary provisions for both rules. Confirm the jurisdiction, entity, transition and reference date. A matching letter and a nonempty citation are only a starting point. For a claimed cue, inspect the identified probe questions individually and together. “Not assessed” leaves cue review open.
3. Use the prepared private ledger, or copy [the blank ledger header](adjudication-template.csv) into the coordinator folder. In the ledger record the source return rows and file fingerprints, the reviewer IDs, the evidence and the reason for the decision. Use **retain**, **revise**, **exclude** or **seek clarification**. Record the supported current and prior answers and effective date where established. Preserve each independent response even when the coordinator reaches a different conclusion. Leave the decision pending while material uncertainty remains.
4. Record follow-up in the tracker. Use the assignment close date when its outstanding items have been reconciled. Apply accepted bank or grounding changes through a separately versioned draft and rerun validation before lock. The comparison command only regenerates the HTML report. It does not edit the tracker, ledger, returns, key, draft or probe.

## Repeating the dry run

Run from the repository root. Tests construct synthetic workbooks and their fingerprint receipt in a temporary folder.

```sh
python3 -m unittest discover -s RA-3/v6/reconciliation -p 'test_reconcile.py'
```

The tests cover agreement, disagreement, uncertainty, partial and out-of-scope responses, overlapping reviewers, revised and duplicate submissions, modified worksheets, identity mismatches, fingerprint drift and an empty inbox.
