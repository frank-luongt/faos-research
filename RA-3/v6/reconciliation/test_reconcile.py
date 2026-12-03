"""Offline integration tests using generated synthetic workbooks and returns."""
import json
from hashlib import sha256
import tempfile
import unittest
from contextlib import closing
from datetime import date
from pathlib import Path

from openpyxl import Workbook, load_workbook

from reconcile import TRACKER, REPORT, inputs, reconcile, write_report


def sheet(book, title, headers):
    ws = book.create_sheet(title)
    for col, label in enumerate(headers, 1):
        ws.cell(4, col, label)
    return ws


def write_synthetic_workbooks(blind_path, key_path, tracker_path):
    blind, key, tracker = Workbook(), Workbook(), Workbook()
    for book in (blind, key, tracker):
        book.remove(book.active)
    questions = sheet(blind, "Independent review", [
        "Review ID", "Jurisdiction / field", "Question", "Options in presented order",
        "Current choice", "Prior choice", "Change effective date", "Current authority and provision",
        "Prior authority and provision", "Accept / revise / reject", "Reason or proposed revision",
        "Probe ID(s) and cue, if assessed", "Reviewer", "Review date",
    ])
    answers = sheet(key, "Answer key", [
        "Review ID", "Bank item ID", "Question", "Current choice", "Superseded choice",
        "Draft effective date", "Source as cited", "Grounding in the draft", "Coordinator review notes",
    ])
    sources = sheet(key, "Sources", ["Review ID", "Bank item ID", "Authority or document", "Source URL"])
    for n in range(1, 61):
        rid, item = f"H8-{n:03d}", f"example-{n}"
        question = f"Which sample label applies in case {n}?"
        questions.append([rid, "Example field", question, "A. Red\nB. Blue\nC. Green\nD. Yellow"])
        answers.append([rid, item, question, "C. Green", "B. Blue", "2023-07-01",
                        "Synthetic reference", "Example evidence", "Example note"])
        sources.append([rid, item, "Synthetic reference", "https://example.test/source"])
    sheet(tracker, "Assignments", [
        "Assignment ID", "Status", "Jurisdiction", "Field", "Assigned review IDs", "Items",
        "Reviewer ID", "Reviewer name / contact", "Invited on", "Invitation reply", "Due date",
        "Files logged", "Closed on", "Follow-up / outstanding IDs",
    ])
    sheet(tracker, "Returns", [
        "Assignment ID", "Reviewer ID", "Received on", "Returned file / path", "Version or revision",
        "Reviewed IDs", "Unassessed / missing IDs", "Intake outcome", "Follow-up or return notes",
    ])
    for book, path in ((blind, blind_path), (key, key_path), (tracker, tracker_path)):
        book.save(path)
        book.close()


class ReturnedWorksheets(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.c = self.root/'coordinator'
        (self.c/'reconciliation').mkdir(parents=True)
        (self.root/'reviewer').mkdir()
        self.template = self.root/'reviewer'/'template.xlsx'
        self.keyfile = self.c/'key.xlsx'
        write_synthetic_workbooks(self.template, self.keyfile, self.c/TRACKER)
        receipt = {"outputs": {
            role: {"file": str(path.relative_to(self.root)), "sha256": sha256(path.read_bytes()).hexdigest()}
            for role, path in (("reviewer", self.template), ("coordinator", self.keyfile))
        }}
        (self.c/'preparation-validation.json').write_text(json.dumps(receipt))
        self.key = inputs(self.c)[2]
        with closing(load_workbook(self.c/TRACKER)) as book:
            self.add_assignment(book,5,'TEST-1','R-one')
            book.save(self.c/TRACKER)
        self.next_row=5

    def add_assignment(self,book,n,aid,reviewer):
        for j,v in {1:aid,5:'H8-001, H8-002',7:reviewer,8:'Example Reviewer <example@example.test>'}.items():
            book['Assignments'].cell(n,j,v)

    def log(self,path,aid='TEST-1',reviewer='R-one',day=1,version=None,details=()):
        with closing(load_workbook(self.c/TRACKER)) as b:
            fields=[aid,reviewer,date(2026,12,day),path,version,*details]
            for j,v in enumerate(fields,1):
                if v is not None:
                    b['Returns'].cell(self.next_row,j,v)
            self.next_row+=1
            b.save(self.c/TRACKER)

    def returned(self,name='return.xlsx',ids=('H8-001','H8-002'),reviewer='R-one',edit=None):
        with closing(load_workbook(self.template)) as b:
            s=b['Independent review']
            for rid in ids:
                n=int(rid[-3:])+4
                k=self.key[rid]
                for j,v in enumerate([k[3][0].lower(),k[4][0],date.fromisoformat(k[5]),
                                      'Authority, section 1','Former authority, section 2','Accept',
                                      'Synthetic rationale','not assessed',reviewer,date(2026,12,1)],5):
                    s.cell(n,j).value=v
                s.cell(n,8).hyperlink='https://example.test/current'
            if edit:
                edit(s)
            b.save(self.c/name)
        return name

    def test_full_agreement_and_preservation(self):
        self.log(self.returned(),details=('H8-001, H8-002',None,'Complete'))
        paths=[self.template,self.keyfile,self.c/TRACKER,self.c/'return.xlsx']
        before=[p.read_bytes() for p in paths]
        r,dest=write_report(self.c)
        self.assertEqual(r['issues'],[])
        self.assertEqual([e['flags'] for e in r['items']],[[],[]])
        self.assertIn('https://example.test/current',r['items'][0]['answer']['current_source'])
        self.assertEqual([p.read_bytes() for p in paths],before)
        first=dest.read_bytes()
        self.assertEqual(write_report(self.c)[1].read_bytes(),first)

    def test_disagreement_uncertain_date_source_cue_and_escaping(self):
        def edit(s):
            s['E5']='uncertain';s['F5']='A' if self.key['H8-001'][4][0]!='A' else 'D'
            s['G5']='2024-02-03';s['I5']=None;s['J5']='Revise';s['K5']='<b>synthetic</b>'
            s['L5']='two probes together suggest one choice'
        self.log(self.returned(ids=('H8-001',),edit=edit))
        r,dest=write_report(self.c)
        f=r['items'][0]['flags']
        for flag in ['Current choice needs interpretation','Prior choice differs','Effective date differs',
                     'Missing prior source','Reviewer requests revise','Inspect reported probe cue']:
            self.assertIn(flag,f)
        self.assertIn('&lt;b&gt;synthetic&lt;/b&gt;',dest.read_text())
        self.assertEqual(len(r['items']),1)

    def test_revisions_are_snapshots_duplicates_are_idempotent(self):
        self.log(self.returned(),version='original')
        p=self.returned('revision.xlsx',('H8-002',))
        self.log(p,day=2,version='v2');self.log(p,day=2)
        r=reconcile(self.c)
        self.assertEqual([e['rid'] for e in r['items']],['H8-002'])
        self.assertIn('Previously answered, now absent: H8-001',r['audit'][1]['result'])
        self.assertIn('Duplicate of row 6',r['audit'][2]['result'])
        self.assertEqual(r['items'][0]['return_row'],6)

    def test_reordered_rows_partial_and_outside_scope(self):
        def edit(s):
            s['H6'].hyperlink=None
            a = [c.value for c in s[5]]
            b = [c.value for c in s[6]]
            for j,(v,w) in enumerate(zip(a,b),1):
                s.cell(5,j).value=w;s.cell(6,j).value=v
        self.log(self.returned(ids=('H8-002','H8-003'),edit=edit),details=('H8-001',None,'Complete'))
        r=reconcile(self.c)
        self.assertEqual([e['rid'] for e in r['items']],['H8-002'])
        self.assertIn('Outside scope, excluded: H8-003',r['audit'][0]['result'])
        self.assertTrue(any('Tracker says Complete' in f for f in r['issues']))

    def test_bad_revision_holds_previous_results(self):
        self.log(self.returned())
        self.log(self.returned('changed.xlsx',edit=lambda s:setattr(s['D5'],'value','Altered order')),day=2)
        r=reconcile(self.c)
        self.assertEqual(r['assignments']['TEST-1']['state'],'Hold at intake')
        self.assertEqual(r['items'],[])
        self.assertIn('ordered options changed',r['audit'][1]['result'])

    def test_older_revision_cannot_clear_newer_hold(self):
        self.log(self.returned(), day=1)
        self.log(self.returned('invalid.xlsx', edit=lambda ws: setattr(ws['D5'], 'value', 'Changed options')), day=3)
        self.log(self.returned('older.xlsx', ids=('H8-002',)), day=2)
        result = reconcile(self.c)
        self.assertEqual(result['assignments']['TEST-1']['state'], 'Hold at intake')
        self.assertEqual(result['items'], [])
        self.assertIn('Receipt dates out of order', result['audit'][-1]['result'])
        self.log(self.returned('corrected.xlsx', ids=('H8-001',)), day=3)
        result = reconcile(self.c)
        self.assertEqual([entry['rid'] for entry in result['items']], ['H8-001'])

    def test_duplicate_unknown_ids_changed_question_formula(self):
        for cell,value in [('A5','H8-002'),('A5','H8-900'),('C5','Altered stem'),('E5','=1+1')]:
            with self.subTest(cell=cell,value=value):
                name=self.returned(f'invalid-{self.next_row}.xlsx',edit=lambda s:setattr(s[cell],'value',value))
                self.log(name)
                self.assertTrue(reconcile(self.c)['audit'][-1]['result'].startswith('Hold:'))

    def test_independent_comparisons(self):
        with closing(load_workbook(self.c/TRACKER)) as b:
            self.add_assignment(b,6,'TEST-2','R-two');b.save(self.c/TRACKER)
        self.log(self.returned())
        other='B' if self.key['H8-001'][3][0]!='B' else 'C'
        self.log(self.returned('second.xlsx',reviewer='R-two',edit=lambda s:setattr(s['E5'],'value',other)),
                 aid='TEST-2',reviewer='R-two')
        r=reconcile(self.c)
        self.assertEqual(r['conflicts'],{'H8-001':['current']})
        self.assertEqual(len(r['items']),4)

    def test_shared_file_is_not_independent_evidence(self):
        with closing(load_workbook(self.c/TRACKER)) as b:
            self.add_assignment(b,6,'TEST-2','R-two');b.save(self.c/TRACKER)
        name=self.returned();self.log(name);self.log(name,aid='TEST-2',reviewer='R-two')
        r=reconcile(self.c)
        self.assertEqual(r['items'],[])
        self.assertTrue(any('different reviewers' in x for x in r['issues']))

    def test_missing_file_wrong_assignment_or_reviewer(self):
        self.log('missing.xlsx');self.log('missing.xlsx',aid='UNKNOWN');self.log('missing.xlsx',reviewer='wrong')
        r=reconcile(self.c)
        self.assertEqual(len(r['issues']),3)
        self.assertEqual(r['items'],[])

    def test_hold_is_local_to_one_assignment(self):
        with closing(load_workbook(self.c/TRACKER)) as b:
            self.add_assignment(b,6,'TEST-2','R-two');b.save(self.c/TRACKER)
        self.log('missing.xlsx')
        self.log(self.returned(reviewer='R-two'),aid='TEST-2',reviewer='R-two')
        r=reconcile(self.c)
        self.assertEqual([e['assignment'] for e in r['items']],['TEST-2','TEST-2'])
        self.assertEqual(len(r['issues']),1)

    def test_tracker_layout_drift_fails_before_comparison(self):
        with closing(load_workbook(self.c/TRACKER)) as b:
            b['Returns']['D4']='New field';b.save(self.c/TRACKER)
        with self.assertRaisesRegex(ValueError,'Tracker layout changed'):
            write_report(self.c)

    def test_no_returns_and_baseline_drift(self):
        r,dest=write_report(self.c)
        self.assertEqual(r['items'],[])
        self.assertNotIn(str(self.key['H8-001'][2]),dest.read_text())
        last=dest.read_bytes()
        for path in (self.keyfile,self.template):
            with self.subTest(path=path.name):
                original=path.read_bytes();path.write_bytes(original+b'X')
                with self.assertRaisesRegex(ValueError,'Fingerprint mismatch'):
                    write_report(self.c)
                self.assertEqual((self.c/'reconciliation'/REPORT).read_bytes(),last)
                path.write_bytes(original)


if __name__=='__main__':
    unittest.main(verbosity=2)
