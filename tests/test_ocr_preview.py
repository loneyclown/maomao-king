import base64
from copy import deepcopy
from io import BytesIO
from pathlib import Path
import tempfile,unittest
from unittest.mock import Mock
from PIL import Image
from maomao.vision import TextBox,ocr_details
from maomao.guard.service import GuardService
from maomao.trade.service import TradeService


class OCRPreviewTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.data=Path(self.temp.name);self.image=Image.new('RGB',(100,30),'gray')
    def test_nonmatches_and_low_confidence_rows_are_never_filtered(self):
        rows=[TextBox('購買',.4,(1,1,20,10)),TextBox('其他文字',.99,(30,1,50,10))]
        result=ocr_details(self.image,rows,.8,['購買'])
        self.assertEqual(len(result['rows']),2)
        self.assertFalse(result['hit'])
        self.assertTrue(result['rows'][0]['hit']);self.assertFalse(result['rows'][0]['accepted'])
        self.assertIn('分数不足',result['reason'])
        self.assertEqual(result['rows'][1]['text'],'其他文字')
        self.assertTrue(result['image'].startswith('data:image/png;base64,'))
    def test_no_target_or_empty_result_has_explicit_reason(self):
        result=ocr_details(self.image,[TextBox('任意原文',.99,(1,1,30,10))],.8)
        self.assertIsNone(result['hit']);self.assertIn('未设置目标',result['reason'])
        empty=ocr_details(self.image,[],.8,['目标'])
        self.assertFalse(empty['hit']);self.assertIn('未识别到文字',empty['reason'])
    def test_guard_preview_keeps_raw_ocr_on_nonmatch_without_applying_config(self):
        service=GuardService(self.data);service._ocr=Mock()
        service._ocr.recognize.return_value=[TextBox('实际读到的文字',.91,(1,1,90,12)),TextBox('低分文字',.1,(1,15,50,12))]
        out=BytesIO();self.image.save(out,format='PNG')
        rule=dict(kind='text',text='目标文字',threshold=.8,match='exact',box=[0,0,1,1])
        result=service.test_marker(rule,base64.b64encode(out.getvalue()).decode())
        self.assertFalse(result['hit']);self.assertEqual(len(result['rows']),2)
        service._ocr.recognize.assert_called_once_with(unittest.mock.ANY,confidence=0)
        self.assertFalse((self.data/'guard.json').exists())
    def service(self,boxes):
        service=TradeService(self.data);service.frame=Image.new('RGB',(1920,1080),'gray');service.token='shot'
        service.ocr=Mock();service.ocr.recognize.return_value=boxes
        return service,service.presets()[1]
    def test_trade_test_nonmatch_is_read_only_and_shows_actual_text(self):
        service,profile=self.service([TextBox('購買',.99,(1,1,20,10))]);before=deepcopy(profile)
        result=service.test_region(profile,'shot','buy',[0,0,100,30],'text','不存在')
        self.assertFalse(result['hit']);self.assertEqual(result['rows'][0]['text'],'購買')
        self.assertEqual(profile,before);self.assertFalse((self.data/'trade.json').exists())
    def test_trade_duplicate_targets_do_not_pass_but_all_hits_are_visible(self):
        service,profile=self.service([TextBox('購買',.99,(1,1,20,10)),TextBox('购买',.98,(30,1,20,10))])
        result=service.test_region(profile,'shot','buy',[0,0,100,30],'text','購買|购买')
        self.assertFalse(result['hit']);self.assertIn('2 个',result['reason'])
        self.assertTrue(all(row['hit']for row in result['rows']))
    def test_unparseable_or_low_quality_timer_still_returns_text(self):
        service,profile=self.service([TextBox('OO:3B',.98,(1,1,30,10))])
        result=service.test_region(profile,'shot','timer',[0,0,100,30],'text','')
        self.assertFalse(result['hit']);self.assertEqual(result['rows'][0]['text'],'OO:3B')
        service.ocr.recognize.return_value=[TextBox('12:34',.2,(1,1,30,10))]
        result=service.test_region(profile,'shot','timer',[0,0,100,30],'text','')
        self.assertFalse(result['hit']);self.assertIn('分数不足',result['reason'])
        self.assertEqual(result['rows'][0]['text'],'12:34')
    def test_stale_capture_is_rejected_before_ocr(self):
        service,profile=self.service([])
        with self.assertRaises(ValueError):service.test_region(profile,'old','buy',[0,0,100,30],'text','购买')
        service.ocr.recognize.assert_not_called()
    def test_image_test_compares_existing_sample_without_running_ocr(self):
        service,profile=self.service([])
        result=service.test_region(profile,'shot','buy',[0,0,5,5],'image','')
        self.assertFalse(result['hit']);self.assertEqual(result['mode'],'image')
        self.assertIn('选区小于',result['reason']);service.ocr.recognize.assert_not_called()
