"""Project the same sibling links and historical titles for the encoded-cut and browser checks."""

import copy
import json
import sys
from pathlib import Path


def linked_lines(draft, link, at):
    """The labels made by the current producer and the two ways the old one clipped a link."""
    wording = [link + ' lists all refunds.', 'Compare the reports. Read the invoices from ' + link,
               'Compare the reports. Read the receipts from ' + link, 'Check the totals from ' + link]
    lines = [{**line, 'at': at} for line in draft(wording)]
    frozen = copy.deepcopy(lines)
    frozen[0]['label'] = link[:79] + '…'
    for line in frozen[1:3]:
        line['label'] = line['text'][:46].rpartition(' ')[0] + ' … ' + link[-31:]
    frozen[3]['label'] = 'finish-4'
    return wording, lines, frozen


if __name__ == '__main__':
    root = Path(__file__).resolve().parents[2]
    sys.path[:0] = [str(root), str(root / 'skills/run-delivery/scripts'), str(root / 'skills/delivery-views/scripts')]
    from public_projection import project
    from run_delivery import drafted_finish
    from tests.delivery_views_fixtures import config

    doc, plan = json.load(sys.stdin)
    for marker in ('fabc1234', 'cbad9876'):
        link = 'https://deliveries.example.com/d/' + 'e' * 32 + marker * 4
        doc['state']['siblings'] = [dict(name='web', link=link, addedAt=plan['updated'])]
        _, lines, frozen = linked_lines(drafted_finish, link, plan['updated'])
        doc['state']['finish'] = [dict(id=row['id'], text=row['text'], met=row['id'] == 'finish-1') for row in lines]
        plan['approved']['snapshot']['finish'] = frozen
        for current in (lines, frozen):
            plan['finish'] = current
            print(json.dumps(project(doc, {}, config(), source_fingerprint='1' * 64, plan={'plan': plan})))
