"""Standalone real-browser smoke check: python tests/check_dashboard.py [width]."""
from html import escape
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import json


def main():
    root = Path(__file__).resolve().parents[1]
    edge = Path(os.environ.get("PROGRAMFILES(X86)", "C:/Program Files (x86)")) / "Microsoft/Edge/Application/msedge.exe"
    if not edge.exists():
        raise SystemExit("Microsoft Edge is required for this browser check")
    width = int(sys.argv[1]) if len(sys.argv) > 1 else 620
    drops = '--drops' in sys.argv
    familiar = '--familiar' in sys.argv
    attribute_library = '--attribute-library' in sys.argv
    party = '--party' in sys.argv
    updates = '--updates' in sys.argv
    menu_pointer = '--menu-pointer' in sys.argv
    memory_test = '--memory-test' in sys.argv
    daily = '--daily' in sys.argv
    mystery_shop = '--mystery-shop' in sys.argv
    chaos = '--chaos' in sys.argv
    selection = '--selection' in sys.argv
    character = '--character' in sys.argv
    widget = next((arg.split('=', 1)[1] for arg in sys.argv if arg.startswith('--widget=')), None)
    height = 340 if widget else 800 if character else 1100
    calibration = next((arg.split('=',1)[1] for arg in sys.argv if arg.startswith('--calibration=')), None)
    if calibration not in (None,'settings','attributes','actions','trade'):
        raise SystemExit('Unknown calibration page')
    name = 'attributes' if attribute_library else 'chaos' if chaos else 'party' if party else 'familiar' if familiar else 'boss-drops' if drops else 'dashboard'
    name = calibration or ('mystery-shop' if mystery_shop else 'character-overview' if character else name)
    with tempfile.TemporaryDirectory(prefix="maomao-dashboard-") as directory:
        directory = Path(directory)
        html = ('<!doctype html><html><head><link rel="stylesheet" href="ui.css"></head><body><script src="webview.js"></script><script src="screenshot-selection.js"></script><script src="ocr-preview.js"></script></body></html>'
                if selection else (root / "maomao/ui" / (name+'.html')).read_text(encoding="utf-8"))
        html = html.replace("<head>", '<head><base href="' + escape((root / "maomao/ui").as_uri() + "/", quote=True) + '">')
        fixture = (root / "tests" / ('character_detail_fixture.js' if character else 'mystery_shop_fixture.js' if mystery_shop else 'attribute_library_fixture.js' if attribute_library else 'chaos_fixture.js' if chaos else 'calibration_fixture.js' if calibration else 'screenshot_selection_fixture.js' if selection else 'party_fixture.js' if party else 'familiar_fixture.js' if familiar else 'boss_drops_fixture.js' if drops else 'dashboard_fixture.js')).read_text(encoding="utf-8")
        if attribute_library:
            sys.path.insert(0,str(root))
            from maomao.attributes.library import upgrade
            seed=upgrade(dict(version=1,game_exe='game.exe',presets=[],templates={
                'old-final':dict(name='最终傷害',text='最终傷害：{数值}%',regex=False),
                'old-str':dict(name='力量',text='力量:{数值}',regex=False)}))
            fixture='window.librarySeed='+json.dumps(seed,ensure_ascii=True)+';'+fixture
        if calibration:
            fixture = 'window.calibrationPage="'+calibration+'";'+fixture
        html = html.replace('<script src="webview.js">', "<script>" + fixture + '</script><script src="webview.js">')
        page = directory / "dashboard.html"
        page.write_text(html, encoding="utf-8")
        screenshot = root / "cache" / f"dashboard-{'widget-' + widget + '-' if widget else 'character-' if character else 'daily-' if daily else 'mystery-shop-' if mystery_shop else 'attributes-library-' if attribute_library else 'chaos-' if chaos else calibration+'-' if calibration else 'memory-test-' if memory_test else 'menu-pointer-' if menu_pointer else 'updates-' if updates else 'selection-' if selection else 'party-' if party else 'familiar-' if familiar else 'drops-' if drops else ''}{width}.png"
        screenshot.parent.mkdir(exist_ok=True)
        result = subprocess.run([str(edge), "--headless", "--disable-gpu", "--no-first-run",
            "--no-default-browser-check", "--hide-scrollbars", "--allow-file-access-from-files",
            "--user-data-dir=" + str(directory / "profile"), f"--window-size={width},{height}",
            "--virtual-time-budget=" + str(15000 if attribute_library or familiar or selection or calibration or memory_test or party else 5000), "--screenshot=" + str(screenshot), "--dump-dom", page.as_uri() + f"?width={width}" + ('&drops=1' if drops else '') + ('&updates=1' if updates else '') + ('&menu-pointer=1' if menu_pointer else '') + ('&memory-test=1' if memory_test else '') + ('&daily=1' if daily else '') + (f'#widget={widget}&view=chat' if widget else '')],
            capture_output=True, timeout=45)
        output = result.stdout.decode("utf-8", errors="replace")
        assert result.returncode == 0, result.stderr.decode("utf-8", errors="replace")[-2000:]
        if 'data-test-result="passed"' not in output:
            (root / "cache/dashboard-failure.html").write_text(output, encoding="utf-8")
            raise AssertionError("Browser check failed; see cache/dashboard-failure.html")
        print(f"Dashboard browser checks passed at width {width}; screenshot: {screenshot}")


if __name__ == "__main__":
    main()
