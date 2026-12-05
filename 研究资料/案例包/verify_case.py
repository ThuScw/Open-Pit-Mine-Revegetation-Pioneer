"""Verify downloaded evidence hashes and the temporal boundary of result files."""
from pathlib import Path
import csv,hashlib,json,datetime,os
ROOT=Path(__file__).resolve().parent
def main():
    count=0
    for path in (ROOT/'data/raw/crops').glob('*.tif'):
        meta=json.loads(path.with_suffix('.json').read_text(encoding='utf-8'))
        assert hashlib.sha256(path.read_bytes()).hexdigest()==meta['crop_sha256'],str(path)
        assert len(meta['sources'])==4
        count+=1
    assert count>0,'没有裁剪观测数据'
    print(f'PASS: {count} 个遥感裁剪文件 SHA-256 一致')
    pred=Path(os.environ.get('MINEGUARD_VERIFY_RESULTS',str(ROOT/'results')))/'predictions.csv'
    if pred.exists():
        rows=list(csv.DictReader(pred.open(encoding='utf-8-sig')))
        for r in rows:
            assert r['origin']<=r['target_start']<r['target_end']
            assert -1<=float(r['prediction'])<=1
            assert float(r['q10'])<=float(r['q90'])
        print(f'PASS: {len(rows)} 条预测的输出时间边界、数值范围及区间次序')
    print('校验完成：数据文件与预测结果结构一致。')
if __name__=='__main__':main()
