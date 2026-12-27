"""Frozen geography, disjoint model development and reconstructible product audits."""
import csv
import hashlib
import json
from pathlib import Path
from unittest import TestCase
import xml.etree.ElementTree as ET
import numpy as np
import rasterio
from scipy.ndimage import distance_transform_edt
from rasterio.features import geometry_mask
from rasterio.warp import transform_geom
import radar_transfer as radar
import south_model as v2
from tools.build_radar import pair_days

P=Path(__file__).resolve().parents[1]/'data/remote23/phenology'
ZONE='south-w500-e3000'


def read(path):
    return json.loads(path.read_text(encoding='utf8'))


class RadarAudit(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ex=read(P/'study.json')['experiment']
        cls.report=cls.ex['scopes'][ZONE]
        with rasterio.open(P/'transfer_2025.tif') as src:
            cls.grid=src.profile
            cls.layers=dict(zip(src.descriptions,src.read()))
        cls.south=cls.layers['south']==1

    def test_fixed_suite_and_independent_comparison(self):
        m=self.south
        self.assertEqual(int(m.sum()),604)
        self.assertEqual(hashlib.sha256(m.astype('uint8').tobytes()).hexdigest(),radar.MASK_SHA)
        self.assertEqual(self.report['diagnosis']['cross'],[[0,124,0,0],[0,0,0,0],[0,474,4,2]])
        self.assertEqual(self.report['io_unknown'],2)
        for key in ('sar_only','radar','radar_mix','radar_anchor','balanced','coverage','unweighted'):
            cells=self.layers[key]
            self.assertFalse(cells[~m].any())
            self.assertTrue(np.all(np.isin(cells[m],[0,1,2,3])))
            for ref,metrics in [('reference',self.report[key]),('io_2025',self.report['io_2025'][key])]:
                label=self.layers[ref]
                matrix=[[int((m & (cells==j)&(label==i)).sum()) for j in (1,2,3)] for i in (1,2,3)]
                self.assertEqual(metrics['matrix'],matrix)
                self.assertEqual(metrics['pairs'],604 if ref=='reference' else 602)
                self.assertEqual(sum(map(sum,matrix))+sum(metrics['abstained']),metrics['pairs'])
                self.assertIsNone(metrics['classes'][1 if ref=='reference' else 0]['recall'])
        self.assertEqual(self.report['diagnosis']['review'],int(self.layers['balanced_review'][m].sum()))
        self.assertEqual(int((self.layers['product_disagree'][m]==255).sum()),2)
        self.assertEqual(self.report['diagnosis']['signal']['impervious']['repeated_high'],100)
        self.assertTrue(np.all(self.layers['radar_review'][m & (self.layers['radar']==1)]==1))

    def test_external_development_and_pairing(self):
        src=read(P/'radar_sources.json')
        self.assertEqual({r['orbit'] for r in src['scenes']},{105})
        self.assertEqual(pair_days({r['date'] for r in src['scenes']}),src['pairs'])
        self.assertEqual(len(src['pairs']),15)
        for i in (0,1):
            self.assertEqual(len(set(p[i] for p in src['pairs'])),len(src['pairs']))
        self.assertTrue(all(p[2]<=6 for p in src['pairs']))
        zones=read(P.parents[1]/'xilutian21/design_zones.geojson')['features']
        area=next(z['geometry'] for z in zones if z['properties']['id']==ZONE)
        region=geometry_mask([transform_geom('EPSG:4326',self.grid['crs'],area)],self.south.shape,
                             self.grid['transform'],all_touched=True,invert=True)
        with np.load(P/'radar_features.npz',allow_pickle=False) as features:
            np.testing.assert_array_equal(features['area'],region)
            np.testing.assert_array_equal(features['external'],distance_transform_edt(~region)*30>400)
            self.assertFalse(np.any(features['labels'][~features['external']]))
            self.assertTrue(region[self.south].all())
            self.assertEqual(set(features.files),{'area','external','labels','n2021','n2025','x2021','x2025'})
            dev=features['labels']>0
            held=np.zeros(dev.shape,int)
            for train,test in radar.folds(dev):
                self.assertTrue((distance_transform_edt(~train)[test]>5).all())
                held+=test
            np.testing.assert_array_equal(held,dev)
        with self.assertRaisesRegex(ValueError,'test set changed'):
            radar.predict(P,~self.south,self.grid)

    def test_same_coordinates_and_exported_files(self):
        for file,digest in self.ex['files'].items():
            self.assertEqual(hashlib.sha256((P/file).read_bytes()).hexdigest(),digest)
        ET.parse(P/'transfer_2025.svg')
        with (P/'transfer_2025.csv').open(encoding='utf-8-sig') as f:
            rows=[r for r in csv.DictReader(f) if r['south']=='1']
        ij=[(int(r['row']),int(r['col'])) for r in rows]
        self.assertEqual(ij,list(zip(*np.where(self.south))))
        for field,v in self.layers.items():
            np.testing.assert_array_equal([int(r[field]) for r in rows],v[self.south])
        with (P/'south_604.csv').open(encoding='utf-8-sig') as f:
            focused=list(csv.DictReader(f))
        self.assertEqual(len(focused),604)
        self.assertEqual({(int(r['行']),int(r['列'])) for r in focused},set(ij))
        for r in focused:
            loc=int(r['行']),int(r['列'])
            self.assertEqual(r['本版三分类'],['未定','背景','低植被','树冠'][self.layers['balanced'][loc]])
            self.assertEqual(r['优先核查']=='是',bool(self.layers['review_flags'][loc]))
            self.assertEqual(bool(r['核查依据']),r['优先核查']=='是')

    def test_batch_invariant_forest(self):
        rng=np.random.default_rng(375)
        x=rng.normal(size=(900,9))
        y=1+np.argmax(x[:,:3],axis=1)
        model=v2.fit_forest(x,y,n_trees=7)
        z=rng.normal(size=(61,9))
        first=v2.scores(model,z)
        np.testing.assert_array_equal(first,np.vstack([v2.scores(model,a) for a in np.array_split(z,7)]))
        order=rng.permutation(len(z))
        np.testing.assert_array_equal(first[order],v2.scores(model,z[order]))
        np.testing.assert_allclose(first.sum(1),1)
        np.testing.assert_array_equal(first[:1],v2.scores(model,z[:1]))

    def test_inner_folds_and_untouched_control(self):
        with np.load(P/'radar_features.npz') as features:
            labelled=features['labels']>0
        visited=np.zeros_like(labelled,int)
        for fit,held,control in v2.subsets(v2.partition(labelled.shape),labelled):
            self.assertFalse(((fit|held)&self.south).any())
            self.assertFalse((control&self.south).any())
            self.assertTrue((distance_transform_edt(~fit)[held]>5).all())
            self.assertTrue((distance_transform_edt(~control)[fit|held]>5).all())
            visited+=held
        self.assertEqual(visited.max(),1)
        self.assertEqual(set(self.layers['balanced'][self.south]),{1,2,3})
        self.assertFalse(self.layers['balanced'][~self.south].any())
        d=self.report['diagnosis']
        self.assertEqual(d['reasons'],[int(((self.layers['review_flags']&i)>0).sum()) for i in (1,2,4,8)])
        self.assertTrue(np.array_equal(self.layers['review_flags']>0,self.layers['balanced_review']>0))

    def test_disagreement_notes_consistent_across_json(self):
        from south_diagnosis import screening_notes
        d=self.report['diagnosis']
        self.assertEqual(screening_notes(d),d['notes'])
        native={**d,**{k:{int(y):v for y,v in d[k].items()} for k in ('history','purity')}}
        self.assertEqual(screening_notes(native),d['notes'])

    def test_no_optical_label_input_needed_for_full_replay(self):
        # Only radar features + held-out 2021 labels, metadata, and historical structure.
        from tempfile import TemporaryDirectory
        from shutil import copyfile
        with TemporaryDirectory() as folder:
            dest=Path(folder)/'remote23/phenology'
            dest.mkdir(parents=True)
            for f in ('radar_features.npz','radar_sources.json','radar_detail.json','radar_detail.npz'):
                copyfile(P/f,dest/f)
            canopy=Path('xilutian21/canopy_structure.tif')
            (Path(folder)/canopy.parent).mkdir()
            copyfile(P.parents[1]/canopy,Path(folder)/canopy)
            predictions,meta=radar.predict(dest,self.south,self.grid)
        for key,arr in predictions.items():
            np.testing.assert_array_equal(arr,self.layers[key])
        self.assertEqual(meta['selected'],self.report['radar_model']['selected'])
        self.assertEqual(meta['dev'],self.report['radar_model']['dev'])
        self.assertEqual(meta['v2'],self.report['balanced_model'])
