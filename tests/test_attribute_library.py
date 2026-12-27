from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

from maomao.attributes.library import familiar_catalog, familiar_templates, upgrade
from maomao.attributes.service import AttributeService, validate
from maomao.attributes.template_rules import compile_template, normalize_text, validate_library


class TypedLibraryTests(unittest.TestCase):
    def test_legacy_rule_ids_text_and_thresholds_survive_import(self):
        original = dict(version=1,game_exe='game.exe',aliases={},templates={
            'old-final':dict(name='最终傷害',text='最终傷害：{数值}%',regex=False)},presets=[
                dict(id='rule',name='旧方案',kind='template',config=dict(groups=[dict(name='目标',required=1,
                    conditions=[dict(template='old-final',values={'数值':dict(op='ge',value=20)})])]))])
        document = upgrade(deepcopy(original))
        validate(document)
        self.assertEqual(document['presets'],original['presets'])
        self.assertEqual(document['templates']['old-final']['text'],original['templates']['old-final']['text'])
        self.assertEqual(document['templates']['old-final']['type_id'],'familiar')
        self.assertEqual(document['templates']['old-final']['familiar']['options'][0]['id'],40016)
        self.assertEqual(len(document['templates']),37)
        self.assertEqual(upgrade(deepcopy(document)),document)

    def test_imported_catalog_covers_every_id_and_matches_both_values(self):
        templates = familiar_templates()
        self.assertEqual(len(templates),37)
        self.assertEqual(sorted(row['id'] for item in templates.values() for row in item['familiar']['options']),
                         list(range(40001,40045)))
        for item in templates.values():
            pattern, _ = compile_template(item['text'])
            for row in item['familiar']['options']:
                for kind in ('normal','special'):
                    self.assertIsNotNone(pattern.fullmatch(normalize_text(row[kind],{})),(row['id'],kind))
        catalog = familiar_catalog()
        self.assertEqual(len(catalog['client_sha256']),64)
        luk = next(row for row in catalog['options'] if row['id']==40023)
        self.assertEqual((luk['normal_value'],luk['special_value']),(14,20))

    def test_types_allow_same_name_across_types_and_reject_broken_references(self):
        item = dict(name='物理攻擊力',text='物理攻擊力:{数值}%')
        document = dict(types={'general':'通用','familiar':'怪怪'},templates={
            'a':dict(item,type_id='general'),'b':dict(item,type_id='familiar')})
        validate_library(document)
        document['templates']['b']['type_id']='general'
        with self.assertRaisesRegex(ValueError,'同一类型'):
            validate_library(document)
        document['templates']['b']['type_id']='missing'
        with self.assertRaisesRegex(ValueError,'不存在'):
            validate_library(document)
        document['types']={'general':'同名','familiar':'同名'}
        with self.assertRaisesRegex(ValueError,'类型'):
            validate_library(document)

    def test_deleted_seed_is_not_recreated_and_metadata_survives_save(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'attributes.json'
            path.write_text(json.dumps(dict(version=1,game_exe='',templates={},presets=[])),encoding='utf-8')
            service=AttributeService(Path(folder))
            before=path.read_bytes()
            loaded=service.load()
            self.assertEqual(path.read_bytes(),before)
            document=loaded['document']
            del document['templates']['familiar-40001']
            document['templates']['familiar-40023']['name']='自定义名称'
            saved=service.save(document,loaded['revision'])
            self.assertNotIn('familiar-40001',saved['document']['templates'])
            self.assertEqual(saved,service.load())
            self.assertEqual(saved['document']['templates']['familiar-40023']['familiar']['options'][0]['special_value'],20)


if __name__=='__main__':
    unittest.main()
