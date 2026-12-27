"""Recompile web evidence and the standalone south-zone report in an isolated workspace."""
from pathlib import Path
import argparse
import json
import sys
import tempfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from server import App
from assessment_report import route_professional
from remote23 import compile_summary
from tools.catalogue import save, BASE

NAME='西露天矿南帮-2021至2025年盛夏绿化修复评估'
SCOPE={'zone_id':'south-w500-e3000','period':'opt-summer_2021_2025'}


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--write',action='store_true',help='Explicitly run the configured model')
    parser.add_argument('--skip-summary',action='store_true')
    parser.add_argument('--latest', action='store_true', help='Publish the latest matched autumn pair')
    args=parser.parse_args()
    scope = dict(SCOPE,period='opt-autumn_2025_2026') if args.latest else SCOPE
    name = '西露天矿南帮-2025至2026年秋季绿化修复评估' if args.latest else NAME
    if not args.skip_summary:
        print(compile_summary(ROOT),flush=True)
    with tempfile.TemporaryDirectory() as temp:
        app=App(state=Path(temp)/'state')
        if args.write:
            prose=route_professional(app,'POST','/api/pro/report/generate',scope)
            print(prose,flush=True)
            if prose['status']!='ready':
                raise RuntimeError('解读未通过校验')
            save(BASE/'briefs'/(prose['fingerprint']+'.json'),prose)
        report=route_professional(app,'GET','/api/pro/report/summary',scope)
        if not args.latest and not report.get('seasonal'):
            raise ValueError('请先生成全过境复算结果')
        from assessment_report import document
        target=ROOT.parent/'交付'
        target.mkdir(exist_ok=True)
        (target/(name+'.html')).write_text(document(report),encoding='utf8')
        save(target/(name+'-证据.json'),report)
        print(report['narrative']['status'],report['optical']['methods']['snap']['delta'])


if __name__=='__main__':
    main()
