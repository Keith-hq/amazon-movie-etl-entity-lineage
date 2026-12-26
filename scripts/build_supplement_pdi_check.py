"""Create an isolated PDI job exercising one supplement entry."""
import argparse
from pathlib import Path
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stage', choices=('SUPPLEMENT', 'SNAP2006'), default='SUPPLEMENT')
    parser.add_argument('--output', type=Path, default=ROOT / 'reports/edition_audit_20261214/SUPPLEMENT_CHECK.kjb')
    args = parser.parse_args()
    stage = args.stage
    tree = ET.parse(ROOT / 'pdi/J00.kjb')
    root = tree.getroot()
    root.find('name').text = stage + '_CHECK'
    entries = root.find('entries')
    for entry in list(entries):
        if entry.findtext('name') not in {'START', stage, 'FAIL', 'SUCCESS'}:
            entries.remove(entry)
    hops = root.find('hops')
    for hop in list(hops):
        hops.remove(hop)
    for source, destination, evaluation, unconditional in [
        ('START',stage,'Y','Y'),(stage,'SUCCESS','Y','N'),(stage,'FAIL','N','N')]:
        hop = ET.SubElement(hops, 'hop')
        for key, value in [('from',source),('to',destination),('from_nr','0'),('to_nr','0'),
                           ('enabled','Y'),('evaluation',evaluation),('unconditional',unconditional)]:
            ET.SubElement(hop,key).text = value
    ET.indent(root, space='  ')
    args.output.parent.mkdir(parents=True, exist_ok=True)
    tree.write(args.output, encoding='UTF-8', xml_declaration=True)
    print(args.output)


if __name__ == '__main__':
    main()
