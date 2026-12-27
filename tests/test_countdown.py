from pathlib import Path
import tempfile,unittest
from unittest.mock import Mock
from PIL import Image,ImageDraw
from maomao.trade.countdown import seven_segment,read_countdown
from maomao.trade.service import TradeService
from maomao.trade.desktop import TradeDesktop
from maomao.vision import TextBox

FIXTURES=Path(__file__).parent/'fixtures/trade'

class CountdownTests(unittest.TestCase):
    def test_real_timer_screenshots_and_scaled_versions(self):
        for digits in ('1930','2746','2105','2536'):
            with Image.open(FIXTURES/('timer-'+digits+'.png'))as source:
                for scale in (.75,1,1.5):
                    with self.subTest(digits=digits,scale=scale):
                        image=source.resize((round(source.width*scale),round(source.height*scale)))
                        result=seven_segment(image)
                        self.assertIsNotNone(result)
                        self.assertEqual(result['text'],digits[:2]+':'+digits[2:])
                        self.assertEqual(result['seconds'],int(digits[:2])*60+int(digits[2:]))
    def test_eight_is_distinct_from_zero(self):
        with Image.open(FIXTURES/'timer-1930.png')as source:image=source.convert('RGB')
        ImageDraw.Draw(image).rectangle((117,28,132,32),fill=(255,220,30))
        self.assertEqual(seven_segment(image)['text'],'19:38')
    def test_bad_ocr_does_not_override_structurally_recognized_timer(self):
        ocr=Mock()
        with Image.open(FIXTURES/'timer-1930.png')as image:
            reading=read_countdown(image,ocr,.7)
        self.assertEqual(reading['seconds'],1170);self.assertEqual(reading['reader'],'数码管')
        ocr.recognize.assert_not_called()
    def test_ordinary_text_timer_falls_back_to_ocr(self):
        ocr=Mock();ocr.recognize.return_value=[TextBox('01:30',.99,(0,0,40,20))]
        reading=read_countdown(Image.new('RGB',(100,30),'gray'),ocr,.7)
        self.assertEqual(reading['seconds'],90);self.assertEqual(reading['reader'],'OCR')
    def test_blank_and_clipped_digits_are_not_guessed(self):
        self.assertIsNone(seven_segment(Image.new('RGB',(100,30),'gray')))
        with Image.open(FIXTURES/'timer-1930.png')as image:
            self.assertIsNone(seven_segment(image.crop((35,0,150,60))))
        ocr=Mock();ocr.recognize.return_value=[TextBox('旧福',.3,(0,0,30,20))]
        with self.assertRaises(ValueError):read_countdown(Image.new('RGB',(100,30),'gray'),ocr,.7)
    def test_preview_calibration_and_runtime_share_reader_with_raw_ocr_preserved(self):
        with tempfile.TemporaryDirectory()as directory:
            service=TradeService(Path(directory));profile=service.presets()[1]
            with Image.open(FIXTURES/'timer-1930.png')as source:crop=source.convert('RGB')
            service.frame=Image.new('RGB',(1920,1080),'gray');service.frame.paste(crop,(10,10));service.token='timer'
            service.ocr=Mock();service.ocr.recognize.return_value=[TextBox('1旧分福',.3,(0,0,30,20))]
            region=[10,10,crop.width,crop.height]
            preview=service.test_region(profile,'timer','timer',region,'text','')
            self.assertTrue(preview['recognized']);self.assertEqual(preview['reader'],'数码管')
            self.assertIn('19:30',preview['reason']);self.assertEqual(preview['rows'][0]['text'],'1旧分福')
            calibrated=service.calibrate(profile,'timer','timer',region,'text','')
            profile=calibrated['profile'];self.assertEqual(profile['end']['region'],region)
            self.assertIn('1170',calibrated['message'])
            adapter=TradeDesktop(Mock(),Mock(),profile,service.ocr,Mock(),Mock(),Mock())
            self.assertEqual(adapter.read_time(service.frame),1170)

    def test_single_minute_real_screenshot_and_scales(self):
        with Image.open(FIXTURES/'timer-single-minute.png')as source:
            for scale in (.75,1,1.5):
                with self.subTest(scale=scale):
                    image=source.resize((round(source.width*scale),round(source.height*scale)))
                    reading=read_countdown(image,Mock(),.7)
                    self.assertEqual(reading['text'],'7:09')
                    self.assertEqual(reading['seconds'],429)

    def timer_from_game_digits(self,minutes,seconds):
        with Image.open(FIXTURES/'timer-1930.png')as im:a=im.convert('RGB')
        with Image.open(FIXTURES/'timer-2746.png')as im:b=im.convert('RGB')
        with Image.open(FIXTURES/'timer-2536.png')as im:c=im.convert('RGB')
        glyphs={'0':a.crop((114,13,135,48)),'1':a.crop((26,13,33,48)),'2':b.crop((8,3,32,36)),
                '3':a.crop((89,13,111,48)),'4':b.crop((76,3,96,36)),'5':c.crop((32,3,56,36)),
                '6':b.crop((98,3,117,36)),'7':b.crop((30,3,49,36)),'9':a.crop((35,13,56,48))}
        eight=glyphs['0'].copy();ImageDraw.Draw(eight).rectangle((3,15,18,19),fill=(255,220,30));glyphs['8']=eight
        canvas=Image.new('RGB',(180,54),(8,8,8))
        for char,x in zip(str(minutes)+seconds,(30,105,133)):canvas.paste(glyphs[char],(x,8))
        return canvas

    def test_each_single_minute_uses_the_gap_before_seconds(self):
        for minute in range(10):
            with self.subTest(minute=minute):
                result=seven_segment(self.timer_from_game_digits(minute,'59'))
                self.assertIsNotNone(result)
                self.assertEqual(result['seconds'],minute*60+59)

    def test_end_threshold_can_be_read_at_one_minute_and_below(self):
        self.assertEqual(read_countdown(self.timer_from_game_digits(1,'00'),Mock(),.7)['seconds'],60)
        self.assertEqual(read_countdown(self.timer_from_game_digits(0,'59'),Mock(),.7)['seconds'],59)

    def test_single_minute_preview_and_runtime_use_same_reader(self):
        with tempfile.TemporaryDirectory()as directory:
            service=TradeService(Path(directory));profile=service.presets()[1]
            with Image.open(FIXTURES/'timer-single-minute.png')as im:crop=im.convert('RGB')
            service.frame=Image.new('RGB',(1920,1080),'gray');service.frame.paste(crop,(10,10));service.token='single'
            service.ocr=Mock();service.ocr.recognize.return_value=[TextBox('る旧秒',.2,(0,0,40,20))]
            region=[10,10,crop.width,crop.height];profile['end'].update(mode='countdown',seconds=60,region=region)
            result=service.test_region(profile,'single','timer',region,'text','')
            self.assertTrue(result['recognized']);self.assertIn('7:09',result['reason'])
            adapter=TradeDesktop(Mock(),Mock(),profile,service.ocr,Mock(),Mock(),Mock())
            self.assertEqual(adapter.read_time(service.frame),429)
