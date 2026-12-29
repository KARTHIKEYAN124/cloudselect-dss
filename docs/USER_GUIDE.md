# CloudSelect user guide

## Start an evaluation

1. Install the application from the [README](../README.md#install-and-run) or a reviewed [standalone ZIP](STANDALONE_INSTALLATION.md). Start Flask on loopback with debug off and open [port 5088](http://127.0.0.1:5088).
2. On **Requirements**, enter minimum vCPU and RAM, data storage capacity, estimated monthly internet outbound traffic, monthly runtime, and (if known) monthly billable disk operations. RAM is in GiB. Storage and traffic accept GB or GiB. Zero outbound traffic and zero disk operations are valid. Leave disk operations blank if unknown; Azure SSD operation charges and its total estimate will remain incomplete. The estimation month uses 730 hours as a convention, distinct from a calendar month's duration.
3. Enter a positive monthly budget cap or leave it blank. A certification is optional. When selected, the application requires deployment-level evidence where applicable. A generic provider certification listing cannot confirm your deployment.
4. Allocate weights to cost, security fit, scalability, performance, and ease of management. The form accepts totals within 0.01 percentage points of 100%. The engine divides each weight by the accepted total. Zero weight removes that criterion's contribution.
5. Submit the workload or open **Scenarios** to start with a preset. A–C are historical cases. D is an assumed part-time development workspace, E is an assumed PCI DSS workload, and F needs more capacity than the compared configurations. Use **Edit requirements** to adjust the workload. Notes are optional. Keep confidential data out of shared worksheets and demonstrations.

Live provider pricing is enabled by default and refreshes at most once per hour.
Azure requires no credentials. AWS needs the local AWS credential chain with
read-only `pricing:GetProducts`; Google Cloud needs user ADC/OAuth. Setup steps
are in the [README](../README.md#configure-live-pricing-credentials). Failed
provider lookups appear as unavailable costs, not as stale snapshot rates. The
live catalog currently prices only the three VM sizes listed on the form.

## Read the results

**Providers** shows the scoped AWS, Azure, and Google Cloud alternatives and
their sources. **Results** shows capacity checks, monthly line items,
eligibility, criterion evidence, and sensitivity.

| Result | Meaning |
| --- | --- |
| Complete scoped estimate | All required cost lines in the documented configuration have amounts. Only this estimate can confirm affordability. An actual bill depends on the deployed system and account. |
| Partial subtotal | One or more required cost lines remain unavailable. A subtotal above the cap can establish budget failure. A subtotal below the cap leaves affordability unknown. |
| Confirmed | Hard requirements and every positively weighted criterion are supported. The candidate receives an exact weighted score and relative rank. |
| Provisional | A mandatory requirement or positively weighted criterion is unresolved. The candidate is unranked. |
| Excluded | A known mandatory requirement fails. |

The form's weight status confirms only that weights total 100%; it does not
guarantee that a candidate meets your budget or workload or has complete
evidence. If no candidate passes every hard rule, Results shows a
**best-effort option** when supported evidence or a cost subtotal is available.
It is not a recommendation and may fail the budget or workload requirements.
Its partial score shows what fraction of positively weighted criteria had
usable evidence. If only incomplete cost subtotals are available, the displayed
lowest subtotal is not a comparable total-cost ranking. Review the listed
failures and unknowns before choosing.

Scores sum each normalized weight multiplied by its evidenced rating. Rounded
contributions reconcile with the displayed total. Actual ranks use exact
scores. Equal exact scores share a competition rank and all first-place
ties are shown. A first-place supported alternative is the best among ranked
candidates in the stated scope. Unranked candidates and other providers remain
outside that comparison.

Open each **Weight sensitivity and ranking stability** disclosure. It varies
one criterion at a time from 0% to 100%, redistributing the remaining weights
proportionally. It shows exact change points, ties and intervals. Brackets
include the boundary and parentheses exclude it. Evidence may become required
when a zero weight becomes positive. Cost disclosures also show the effect of
changing the candidate set or egress allowance. Fixed anchors are illustrative.

## Save, validate and replay

Choose **Download evaluation JSON**. The versioned record carries exact values,
scope, evidence references, and software and snapshot fingerprints. Live-priced
records are marked non-replayable; snapshot-mode records can be recomputed from
matching local files. Workload
notes and arbitrary scenario text are omitted. Treat the remaining workload
and budget fields as potentially sensitive. If the evaluation changed since
display, use the recalculation prompt and review fresh results before downloading.

```sh
python -m scripts.verify_evaluation path/to/cloudselect-evaluation-v1.json
```

Replay compares the export to a calculation with matching locally available
software and snapshots. Archived evaluations may need the corresponding
approved Git history. An unavailable revision or fixture is explicitly reported
as unverifiable. Replay establishes agreement with the local model. It does
not certify prices, deployment compliance, or who produced the record.

Stop Flask with **Ctrl+C** and use the [subsequent startup commands](../README.md#install-and-run)
to reopen it. The [installation guide](STANDALONE_INSTALLATION.md#offline-use)
covers a disconnected setup. Missing provider non-cost observations, AWS egress
assumptions and certification applicability remain open. Synthetic tie
examples and local timings carry no provider ranking claim.
