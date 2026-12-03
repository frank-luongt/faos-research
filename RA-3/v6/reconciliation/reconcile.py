"""Build the local RA-3 H8 coordinator report from the tracker and returned XLSX files."""
import argparse
from collections import defaultdict
from contextlib import closing
from datetime import datetime
from email.utils import parseaddr
from hashlib import sha256
from html import escape
from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile
import json
import os
import re
import sys

from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException

TRACKER = "H8-coordinator-tracker.xlsx"
REPORT = "H8-reconciliation.html"
FIELDS = ("current", "prior", "effective", "current_source", "prior_source",
          "disposition", "rationale", "probe", "reviewer", "review_date")


def string(value):
    if isinstance(value, datetime):
        return value.date().isoformat()
    return "" if value is None else str(value).strip()


def iso_date(value):
    for fmt in ("%Y-%m-%d", "%d %B %Y", "%d %b %Y", "%B %d, %Y", "%b %d, %Y"):
        try:
            return datetime.strptime(string(value), fmt).date().isoformat()
        except ValueError:
            pass
    return None


def rows(book, sheet, columns):
    return list(book[sheet].iter_rows(min_row=4, max_col=columns, values_only=True))


def digest(payload):
    return sha256(payload).hexdigest()


def inputs(folder):
    receipt = json.loads((folder / "preparation-validation.json").read_text())
    books = {}
    for role in ("reviewer", "coordinator"):
        ref = receipt["outputs"][role]
        payload = (folder.parent / ref["file"]).read_bytes()
        if digest(payload) != ref["sha256"]:
            raise ValueError(f"Fingerprint mismatch in the {role} workbook")
        with closing(load_workbook(BytesIO(payload), read_only=True)) as book:
            if role == "reviewer":
                header, *data = rows(book, "Independent review", 14)
                frozen = {r[0]: r[:4] for r in data}
            else:
                data = rows(book, "Answer key", 9)[1:]
                keys = {r[0]: r for r in data}
                sources = defaultdict(list)
                for rid, _, label, url in rows(book, "Sources", 4)[1:]:
                    sources[rid].append(f"{label} — {url}")
        books[role] = ref["sha256"]
    if len(frozen) != 60 or keys.keys() != frozen.keys() or sources.keys() != frozen.keys():
        raise ValueError("Worksheet, answer key and source IDs do not cover the same 60 items")
    return header, frozen, keys, sources, books


def read_return(payload, header, frozen, scope):
    with closing(load_workbook(BytesIO(payload), read_only=False, data_only=False, keep_links=False)) as book:
        sheet = book["Independent review"]
        observed, *data = sheet.iter_rows(min_row=4, max_col=14)
        if tuple(c.value for c in observed) != header:
            raise ValueError("Worksheet headers changed")
        responses, outside, seen = {}, [], set()
        for cells in data:
            row = tuple(c.value for c in cells)
            if not any(v is not None and v != "" for v in row):
                continue
            rid = row[0]
            if rid not in frozen or rid in seen:
                raise ValueError(f"Unknown or duplicate review ID: {rid}")
            if frozen[rid] != row[:4]:
                raise ValueError(f"{rid}: jurisdiction, question or ordered options changed")
            seen.add(rid)
            if any(c.data_type in {"f", "e"} for c in cells[4:]):
                raise ValueError(f"{rid}: response contains a formula or Excel error; request its value")
            answers = dict(zip(FIELDS, map(string, row[4:])))
            for field, cell in zip(("current_source", "prior_source"), cells[7:9]):
                link = cell.hyperlink.target if cell.hyperlink else None
                if link and link not in answers[field]:
                    answers[field] = (answers[field] + " " + link).strip()
            if any(answers.values()):
                if rid in scope:
                    responses[rid] = answers
                else:
                    outside.append(rid)
        if not seen:
            raise ValueError("No recognized item rows")
    return responses, outside


def compare(answer, key, reviewer, contact):
    flags, judgments = [], {}
    for field, expected in (("current", key[3][0]), ("prior", key[4][0])):
        choice = answer[field].upper()
        judgments[field] = choice
        if not choice:
            flags.append("Missing " + field + " choice")
        elif choice not in ("A", "B", "C", "D"):
            flags.append(field.title() + " choice needs interpretation")
        elif choice != expected:
            flags.append(field.title() + " choice differs")
    if judgments["current"] in ("A","B","C","D") and judgments["current"] == judgments["prior"]:
        flags.append("Same option selected for both rules")
    effective = iso_date(answer["effective"])
    judgments["effective"] = effective or answer["effective"].casefold()
    if not effective:
        flags.append("Missing or unresolved effective date")
    elif effective != string(key[5]):
        flags.append("Effective date differs")
    for field in ("current_source","prior_source","rationale"):
        if not answer[field]:
            flags.append("Missing " + field.replace("_"," "))
    decision = answer["disposition"].casefold()
    judgments["disposition"] = decision
    if decision != "accept":
        flags.append("Reviewer requests " + decision if decision in ("revise","reject") else "Missing or unclear disposition")
    cue = answer["probe"].casefold().rstrip(".")
    if cue not in ("none found","not assessed"):
        flags.append("Inspect reported probe cue" if cue else "Probe assessment unspecified")
    identities = {reviewer, contact, *parseaddr(contact)}
    if answer["reviewer"].casefold() not in {x.casefold().strip() for x in identities if x.strip()}:
        flags.append("Confirm worksheet reviewer attribution")
    if not iso_date(answer["review_date"]):
        flags.append("Missing or unresolved review date")
    return flags, judgments


def reconcile(folder):
    header, frozen, keys, sources, hashes = inputs(folder)
    payload = (folder / TRACKER).read_bytes()
    hashes["tracker"] = digest(payload)
    with closing(load_workbook(BytesIO(payload), read_only=True, data_only=True)) as tracker:
        assignment_headers, *assignment_rows = rows(tracker, "Assignments", 14)
        return_headers, *logs = rows(tracker, "Returns", 9)
        if tuple(assignment_headers[i] for i in (0,4,6,7)) != (
            "Assignment ID", "Assigned review IDs", "Reviewer ID", "Reviewer name / contact"
        ) or return_headers != (
            "Assignment ID","Reviewer ID","Received on","Returned file / path","Version or revision",
            "Reviewed IDs","Unassessed / missing IDs","Intake outcome","Follow-up or return notes"
        ):
            raise ValueError("Tracker layout changed; verify the assignment and return log columns")
    assignments = {}
    for r in assignment_rows:
        aid = string(r[0])
        if not aid:
            continue
        scope = [s.strip() for s in string(r[4]).split(",")]
        if aid in assignments or len(scope) != len(set(scope)) or set(scope)-frozen.keys():
            raise ValueError(f"{aid}: assignment ID or assigned review IDs conflict with the template")
        assignments[aid] = dict(scope=scope, reviewer=string(r[6]), contact=string(r[7]),
                                state="Awaiting return" if r[6] else "Unassigned", active={}, lineage={},
                                latest_receipt="", last_valid_ids=set())
    audit, issues = [], []
    for n, row in enumerate(logs, 5):
        if not any(string(v) for v in row):
            continue
        aid, reviewer, received, filename, version, logged_ids, logged_missing, outcome, note = map(string,row)
        event = dict(row=n, assignment=aid, version=version, received=received, file=filename,
                     reviewer=reviewer, hash="", result="", tracker_note=note)
        audit.append(event)
        a = assignments.get(aid)
        try:
            if a is None:
                raise ValueError("Unknown return assignment")
            stamp = iso_date(received)
            previous_receipt = a["latest_receipt"]
            if stamp:
                a["latest_receipt"] = max(previous_receipt, stamp)
            if not reviewer or reviewer.casefold() != a["reviewer"].casefold():
                raise ValueError("Return reviewer or assignment does not match the assignment register")
            if not stamp or not filename:
                raise ValueError("Missing or unclear receipt date or returned file path")
            path = Path(filename).expanduser()
            if not path.is_absolute():
                path = folder/path
            data = path.read_bytes()
            file_hash = event["hash"] = digest(data)
            if file_hash in a["lineage"]:
                event["result"] = f"Duplicate of row {a['lineage'][file_hash]}; no additional evidence"
                continue
            if stamp < previous_receipt:
                raise ValueError("Receipt dates out of order; confirm revision sequence in Returns")
            answers, outside = read_return(data, header, frozen, a["scope"])
            a["lineage"][file_hash] = n
            missing = set(a["scope"])-answers.keys()
            omitted = a["last_valid_ids"]-answers.keys()
            a.update(active=answers, last_valid_ids=set(answers), state="Received",
                     active_row=n, active_hash=file_hash)
            notes = []
            if outside:
                notes.append("Outside scope, excluded: "+", ".join(sorted(outside)))
            if omitted:
                notes.append("Previously answered, now absent: "+", ".join(sorted(omitted)))
            for label,text,actual in (("reviewed",logged_ids,set(answers)),("missing",logged_missing,missing)):
                if text and set(re.findall(r"H8-\d{3}",text))!=actual:
                    notes.append(f"Reconcile tracker {label} IDs ({text}) with observed rows")
            if outcome.casefold()=="complete" and missing:
                notes.append("Tracker says Complete but assigned responses are absent")
            event["result"] = f"Read {len(answers)}/{len(a['scope'])} assigned rows with entries"
            if notes:
                event["result"] += ". "+"; ".join(notes)
                issues.extend(f"Returns row {n}: {msg}" for msg in notes)
        except (OSError, ValueError, KeyError, BadZipFile, InvalidFileException, ParseError, SyntaxError) as exc:
            event["result"] = "Hold: "+str(exc)
            issues.append(f"Returns row {n}: {exc}")
            if a is not None:
                a.update(state="Hold at intake", active={})
    by_file = defaultdict(list)
    for aid, a in assignments.items():
        if a["state"] == "Received":
            by_file[a["active_hash"]].append(aid)
    for aids in by_file.values():
        if len({assignments[aid]["reviewer"].casefold() for aid in aids}) > 1:
            issues.append("Identical return attributed to different reviewers: " + ", ".join(aids))
            for aid in aids:
                assignments[aid].update(state="Hold at intake", active={})
    items, opinions = [], defaultdict(list)
    for aid,a in assignments.items():
        for rid in a["scope"]:
            answer = a["active"].get(rid)
            if answer is None:
                continue
            flags, judgment = compare(answer, keys[rid], a["reviewer"], a["contact"])
            entry = dict(assignment=aid, reviewer=a["reviewer"], rid=rid, key=keys[rid],
                         sources=sources[rid], answer=answer, flags=flags, return_row=a["active_row"])
            items.append(entry)
            if "Confirm worksheet reviewer attribution" not in flags:
                opinions[rid].append((entry,judgment))
    conflicts = {}
    for rid, entries in opinions.items():
        reviewers = {e["reviewer"].casefold() for e,_ in entries}
        if len(reviewers)<2:
            continue
        fields=[field for field in ("current","prior","effective","disposition")
                if len({j[field] for _,j in entries if j[field]})>1]
        if fields:
            conflicts[rid]=fields
            for entry,_ in entries:
                entry["flags"].append("Independent responses differ on "+", ".join(fields))
    return dict(hashes=hashes, assignments=assignments, audit=audit, issues=issues,
                items=items, conflicts=conflicts)


def report_html(run):
    def esc(x):
        return escape(string(x), quote=True)
    def table(headers, rows_):
        return ("<table><thead><tr>"+"".join(f"<th>{esc(c)}</th>" for c in headers)+"</tr></thead><tbody>"
                +"".join("<tr>"+"".join(f"<td>{esc(c)}</td>" for c in row)+"</tr>" for row in rows_)
                +"</tbody></table>")
    out=['<!doctype html><html lang="en"><meta charset="utf-8"><title>H8 return reconciliation</title>',
         '<style>body{font:16px/1.45 system-ui,sans-serif;max-width:1100px;margin:2rem auto;padding:0 1rem;color:#17364c}table{border-collapse:collapse;width:100%;margin:1rem 0}th,td{padding:.45rem;border:1px solid #cbd6db;text-align:left;vertical-align:top;overflow-wrap:anywhere;white-space:pre-line}th{background:#eef4f6}details{margin:1rem 0}summary{cursor:pointer;font-weight:600}</style>',
         '<h1>H8 return reconciliation</h1><p>Coordinator copy. The comparison uses the draft key as of 29 November 2026. Expert adjudication is pending.</p>']
    touched={r['rid'] for r in run['items']}
    out.append(f"<p>{len(run['audit'])} return log entries · {len(run['items'])} active item responses · {len(touched)} of 60 distinct items with responses · {len(run['conflicts'])} items with differing independent judgments.</p>")
    if run['issues']:
        out+=['<h2>Intake follow-up</h2>','<ul>'+''.join('<li>'+esc(x)+'</li>' for x in run['issues'])+'</ul>']
    out.append('<h2>Assignments</h2>')
    out.append(table(['Assignment','Reviewer','Intake','Active return log row','Rows with entries','Assigned IDs without an active response'],
                     [(aid,a['reviewer'],a['state'],a.get('active_row','') if a['state']=='Received' else '',
                       f"{len(a['active'])}/{len(a['scope'])}",', '.join(i for i in a['scope'] if i not in a['active']))
                      for aid,a in run['assignments'].items()]))
    if run['audit']:
        out.append('<h2>Return history</h2>')
        out.append(table(['Tracker row','Assignment / reviewer','Received / version','File','File SHA-256','Intake result','Coordinator log note'],
                  [(e['row'],e['assignment']+' / '+e['reviewer'],e['received']+' '+e['version'],e['file'],e['hash'],e['result'],e['tracker_note']) for e in run['audit']]))
    flagged=[i for i in run['items'] if i['flags']]
    groups=[('Items needing follow-up',flagged),('Other comparisons',[i for i in run['items'] if not i['flags']])]
    for label,entries in groups:
        if not entries:
            continue
        out.append(f'<h2>{label} ({len(entries)})</h2>')
        for e in entries:
            ans,k=e['answer'],e['key']
            out.append('<details><summary>'+esc(f"{e['rid']} · {e['assignment']} · {e['reviewer']} · "+(' / '.join(e['flags']) or 'Choices and date match; verify citations'))+'</summary>')
            out.append('<p>'+esc(k[2])+'</p>')
            out.append(table(['Comparison','Independent response','Draft key'],[
                ('Current',ans['current'],k[3]),('Immediately preceding',ans['prior'],k[4]),
                ('Effective date',ans['effective'],k[5]),('Authority for current rule',ans['current_source'],k[6]),
                ('Authority for prior rule',ans['prior_source'],'See the source list; verify the prior provision independently.'),
            ]))
            out.append(table(['Review record','Returned value'],[(label,ans[field]) for label,field in
                            [('Disposition','disposition'),('Reason / proposed revision','rationale'),('Coverage-probe assessment','probe'),
                             ('Reviewer attribution','reviewer'),('Review date','review_date')]]))
            out.append('<p>Bank item '+esc(k[1])+' · tracker return row '+esc(e['return_row'])+'</p><p>Grounded evidence: '+esc(k[7])+'</p><p>Coordinator note: '+esc(k[8])+'</p><ul>'+''.join('<li>'+esc(s)+'</li>' for s in e['sources'])+'</ul></details>')
    out.append('<h2>Input fingerprints</h2>'+table(['Input','SHA-256'],run['hashes'].items())+'</html>')
    return '\n'.join(out)


def write_report(folder):
    run = reconcile(folder)
    target = folder / "reconciliation" / REPORT
    target.parent.mkdir(exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=target.parent, delete=False) as temp:
        path = Path(temp.name)
        try:
            temp.write(report_html(run))
            temp.flush()
            os.fsync(temp.fileno())
        except BaseException:
            path.unlink(missing_ok=True)
            raise
    try:
        os.replace(path,target)
    finally:
        path.unlink(missing_ok=True)
    return run,target


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("coordinator_folder", type=Path, help="Local folder containing the tracker and preparation receipt")
    args = parser.parse_args()
    try:
        result,path = write_report(args.coordinator_folder.resolve())
    except (OSError, ValueError, KeyError, BadZipFile, InvalidFileException) as exc:
        sys.exit(f"Reconciliation stopped. No new report was published. {exc}")
    print(f"{path}\n{len(result['audit'])} logged returns; {len(result['items'])} active responses; {len(result['issues'])} intake warnings or holds.")
    sys.exit(2 if result['issues'] else 0)
