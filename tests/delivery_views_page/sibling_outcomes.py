"""Project the same sibling links and historical titles for the encoded-cut and browser checks."""

import copy
import json
import sys
from pathlib import Path


# A full URL, a clipped identifier, then old 31-character excerpts starting with '/', 'd/' or part of the host.
BOUNDARIES = ((600, 'sales'), (601, 'returns'), (634, 'claims'), (635, 'payments'), (661, 'refunds'))


def linked_lines(tool, link, at):
    """The labels made by the current producer and the two ways the old one clipped a link."""
    wording = [link + ' lists all refunds.',
               'Compare the reports. Read the invoices from every store before publishing the combined quarterly '
               'statement on ' + link,
               'Compare the reports. Read the receipts from ' + link, 'Check the totals from ' + link,
               'Check the refund before dispatch.', 'Check the refund before pickup.']
    for size, noun in BOUNDARIES:
        start = f'Trace payments. Check {noun} in batch '
        end = ' from ' + link
        wording.append(start + '9' * (size - len(start) - len(end)) + end)
    wording = [tool.plan_line(text) for text in wording]
    lines = [{**line, 'at': at} for line in tool.drafted_finish(wording)]
    lines[4]['label'] = 'Confirm the refund before … delivery'
    lines[5]['label'] = 'Confirm the refund before … collection'
    frozen = copy.deepcopy(lines)
    frozen[0]['label'] = link[:79] + '…'
    for line in frozen[1:3] + frozen[6:]:
        line['label'] = line['text'][:46].rpartition(' ')[0] + ' … ' + line['text'][-31:]
    frozen[3]['label'] = 'finish-4'
    return wording, lines, frozen


def mark_outcomes(doc, lines):
    """Quote each title in the lead's confirmation and let the page narrate the marks."""
    doc['state']['finish'] = [dict(id=row['id'], text=row['text'], met=True) for row in lines]
    doc['journal'] = [entry for entry in doc['journal'] if entry['kind'] != 'finish.met']
    for row in lines:
        last = doc['journal'][-1]
        doc['journal'].append(dict(id=last['id'] + 1, at=last['at'], kind='finish.met', subject=row['id'], lane=None,
                                   data=dict(finish=row['id'], by='lead', evidence=f'Passed “{row["label"]}” on a phone.')))


if __name__ == '__main__':
    root = Path(__file__).resolve().parents[2]
    sys.path[:0] = [str(root), str(root / 'skills/run-delivery/scripts'), str(root / 'skills/delivery-views/scripts')]
    from public_projection import project
    import run_delivery
    from tests.delivery_views_fixtures import config

    doc, plan = json.load(sys.stdin)
    for marker in ('fabc1234', 'cbad9876'):
        link = 'https://delivery.example.invalid/d/' + 'e' * 32 + marker * 4
        doc['state']['siblings'] = [dict(name='web', link=link, addedAt=plan['updated'])]
        _, lines, frozen = linked_lines(run_delivery, link, plan['updated'])
        plan['approved']['snapshot']['finish'] = frozen
        for current in (lines, frozen):
            plan['finish'] = current
            mark_outcomes(doc, current)
            print(json.dumps(project(doc, {}, config(), source_fingerprint='1' * 64, plan={'plan': plan})))
