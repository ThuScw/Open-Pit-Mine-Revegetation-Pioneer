from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from engineering23 import handle_field_get, handle_field_post, handle_post as archive_post
from server import App


ROOT = Path(__file__).resolve().parents[1]


def sample():
    return {'sources':[{'id':'field-smoke','title':'现场样方调查原表','issuer':'测试调查组','date':'2025-07-12',
                        'document_version':'初次调查','locator':'原表第1行','scope':'西端帮局部样方'}],
            'plots':[{'id':'plot-smoke','name':'西端帮样方','role':'mine','zone_id':'west-28-5','source_id':'field-smoke',
                      'geometry':{'type':'Point','coordinates':[123.86161,41.8425]},'plot_area_m2':100,
                      'stratum':'坡脚客土','location_error_m':3}],
            'surveys':[{'id':'survey-smoke','plot_id':'plot-smoke','source_id':'field-smoke','date':'2025-07-12',
                        'season':'summer','layer':'tree','scope':'species','species':'刺槐','method':'固定样方现场调查',
                        'observer':'测试调查组','effective_area_m2':100,'cover_pct':35}]}


class DirectFieldObservation(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        home = Path(scratch.name)
        self.work = App(ROOT,home/'state')
        self.demo = App(ROOT,home/'state_demo')

    def test_mine_species_are_reference_names_not_observations(self):
        vegetation = self.work.snapshot()["mine_vegetation"]
        self.assertEqual(vegetation["names"], ["刺槐", "柳树", "山楂树", "尖把梨", "沙棘树", "紫穗槐"])
        for scope in ({}, {"zone_id":"west-28-5"}, {"zone_id":"south-w500-e3000"}):
            field = handle_field_get(self.work, "summary", scope)
            self.assertEqual(field["mine_vegetation"], vegetation)
            self.assertEqual(field["observations"], [])
            self.assertEqual(field["comparisons"], [])

    def test_source_plot_survey_without_construction(self):
        first = handle_field_get(self.work,'summary',{})
        self.assertEqual(first['observations'],[])
        self.assertEqual(first['units'],[])
        self.assertIn('eia-2024',[item['source_id'] for item in first['attachments']])
        self.assertEqual(handle_field_post(self.work,'import',{'records':sample()})['count'],3)
        result = handle_field_get(self.work,'summary',{'zone_id':'west-28-5'})
        measurement = result['observations'][0]
        self.assertEqual(measurement['id'],'survey-smoke')
        self.assertEqual(measurement['cover_pct'],35)
        self.assertEqual(measurement['geometry']['coordinates'],[123.86161,41.8425])
        self.assertIsNone(measurement['unit_id'])
        self.assertIsNone(measurement['survival_known_pct'])
        self.assertNotIn('ledger',result)
        self.assertNotIn('batches',result)
        self.assertEqual(handle_field_get(self.work,'summary',{'from_date':'2025-07-13'})['observations'],[])
        self.assertNotIn('survey-smoke',[row['id'] for row in handle_field_get(self.demo,'summary',{})['observations']])

    def test_standing_count_and_fixed_cohort_are_distinct(self):
        records = sample()
        standing = {**records['surveys'][0],'count_basis':'standing','sampled_count':20,'alive_count':16,
                    'dead_count':2,'unknown_count':2}
        fixed = {**standing,'id':'cohort-smoke','date':'2025-08-12','count_basis':'known_cohort',
                 'cohort_start_date':'2025-06-01','cohort_label':'固定样方编号1—20','cohort_source_id':'field-smoke'}
        records['surveys'] = [standing,fixed]
        handle_field_post(self.work,'import',{'records':records})
        look = {row['id']:row for row in handle_field_get(self.work,'summary',{})['observations']}
        self.assertIsNone(look['survey-smoke']['survival_known_pct'])
        self.assertEqual(look['survey-smoke']['known_alive_fraction_pct'],88.888889)
        self.assertEqual(look['cohort-smoke']['survival_known_pct'],88.888889)
        self.assertEqual((look['cohort-smoke']['survival_lower_pct'],look['cohort-smoke']['survival_upper_pct']),(80,90))
        with self.assertRaisesRegex(ValueError,'固定个体起始记录日期'):
            handle_field_post(self.work,'surveys',{**fixed,'id':'cohort-missing','date':'2025-09-12','cohort_start_date':None})

    def test_source_geo_and_evidence_attachments_preserve_versions(self):
        import base64
        handle_field_post(self.work,'import',{'records':sample()})
        upload = handle_field_post(self.work,'attachments',{'source_id':'field-smoke','filename':'原始样方调查.csv',
                                                            'data_base64':base64.b64encode(b'cover_pct\n35\n').decode('ascii')})
        self.assertIn('/api/pro/field/attachments/download',upload['attachment']['download_url'])
        self.assertEqual(handle_field_post(self.work,'plots',{**sample()['plots'][0],'version':1,
                              'geometry':{'type':'Point','coordinates':[123.8617,41.8425]}})['count'],1)
        data = handle_field_get(self.work,'summary',{})
        self.assertEqual(data['plots'][0]['geometry']['coordinates'],[123.8617,41.8425])
        self.assertEqual(data['observations'][0]['geometry']['coordinates'],[123.86161,41.8425])
        self.assertEqual(data['observations'][0]['plot_version'],1)
        self.assertEqual(data['observations'][0]['source_version'],1)

    def test_existing_spatial_unit_only_links_where_entered(self):
        source = {'id':'arch-boundary','title':'旧档案边界','issuer':'测试','kind':'as_built','date':'2025-07-15',
                  'document_version':'第一版','locator':'归档边界','scope':'西端帮'}
        geometry = {'type':'Polygon','coordinates':[[[123.861,41.842],[123.862,41.842],[123.862,41.843],
                                                       [123.861,41.843],[123.861,41.842]]]}
        unit = {'id':'old-zone','name':'既有评估面','phase_id':'phase-2024','zone_id':'west-28-5',
                'geometry_stage':'as_built','source_id':source['id'],'geometry':geometry}
        archive_post(self.work,'import',{'records':{'sources':[source],'units':[unit]}})
        records = sample()
        records['plots'].append({**records['plots'][0],'id':'plot-linked','unit_id':'old-zone'})
        records['surveys'].append({**records['surveys'][0],'id':'survey-linked','plot_id':'plot-linked'})
        handle_field_post(self.work,'import',{'records':records})
        result = handle_field_get(self.work,'summary',{'unit_id':'old-zone'})
        self.assertEqual([row['id'] for row in result['observations']],['survey-linked'])
        self.assertEqual(set(result['units'][0]),{'id','name','zone_id','geometry','geometry_stage','source_id'})
        self.assertEqual(next(row['evidence_role'] for row in result['sources'] if row['id']=='arch-boundary'),'assessment_boundary')

    def test_rejects_non_observation_writes_and_atomic_malformed_counts(self):
        with self.assertRaisesRegex(ValueError,'只支持来源、样方和调查记录'):
            handle_field_post(self.work,'measurements',{'id':'test'})
        rows=sample()
        rows['surveys'][0].update(count_basis='standing',sampled_count=8,alive_count=5,dead_count=1,unknown_count=1)
        with self.assertRaisesRegex(ValueError,'之和等于抽查'):
            handle_field_post(self.work,'import',{'records':rows})
        self.assertFalse(handle_field_get(self.work,'summary',{})['plots'])

    def test_public_record_export_projects_legacy_archive(self):
        data = handle_field_get(self.demo,'records',{})
        old_plot = next(row for row in data['records']['plots'] if row['id']=='demo-plot-a')
        old_survey = next(row for row in data['records']['surveys'] if row['id']=='demo-ob-a')
        self.assertTrue(old_plot['legacy'])
        self.assertEqual(old_plot['source_id'],'demo-field')
        self.assertEqual(old_plot['geometry']['type'],'Point')
        self.assertEqual(old_survey['alive_count'],16)
        self.assertEqual(old_survey['count_basis'],'standing')
        for row in (old_plot,old_survey,old_survey['support'],*data['zones'],*data['units']):
            self.assertTrue({'phase_id','batch_id','signed_quantity','planned_quantity','planting_ha','tending_ha'}.isdisjoint(row))


if __name__ == '__main__':
    unittest.main()
