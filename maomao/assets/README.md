# 应用图标

- `maomao.png`：内置 image_gen 生成的原始透明 RGBA 图形，保留为设计源图。
- `maomao.ico`：从原图导出的 Windows 图标，包含16、20、24、32、40、48、64、96、128、256像素；只作标准尺寸重采样与格式转换，没有重新绘制。

ICO 用于 PyInstaller 的 EXE 资源、pywebview 原生窗口及 Inno Setup 的安装器／卸载器。桌面和开始菜单快捷方式使用 EXE 内嵌图标。PNG 和此说明无需进入运行包。

## 最终生成提示词

模式：内置 image_gen；透明背景；单张 logo-brand 图标。完整提示词如下：

```text
Create ONE finished Windows desktop application icon for an original Chinese utility called 冒冒大王 (MaoMao King). Use-case: logo-brand, final bitmap application icon, not a mockup or a sheet. The sole subject is a charming original mushroom little king, shown as a bold compact front-facing emblem: a large warm tangerine-orange mushroom cap, a simple cream face/stem with two dark teal oval eyes and one small confident smile, topped by a small chunky three-point golden crown. A few very large cream cap markings are okay, but no tiny spots or decorative particles. Use the existing app's deep teal (#12635D and a darker teal outline) for strong structural outlines, golden yellow for the crown, orange and cream for the mushroom. Make the silhouette distinctive, endearing and clean, like a premium polished desktop utility mascot. Flat / softly shaded vector-like cartoon illustration, exceptionally crisp smooth edges, thick consistent dark teal contours. Compact broad silhouette, nearly square balanced proportions, extremely legible at 16px, 24px, 32px, 48px. Center it and fill about 86 percent of the square canvas with generous transparent margin. Isolated mascot on a genuinely transparent background, with transparent space between contour details. No background tile or frame. No text, no letters, no numbers, no Python snake, no game screenshot, no original game character recreation, no watermark, no mockup, no extra objects. Output one square high-resolution RGBA app icon ready to export as Windows ICO.
```

重新导出 ICO（已安装的 Pillow）：

```powershell
.venv/Scripts/python.exe -c "from PIL import Image; im=Image.open('maomao/assets/maomao.png'); im.save('maomao/assets/maomao.ico', format='ICO', sizes=[(n,n) for n in (16,20,24,32,40,48,64,96,128,256)])"
```
