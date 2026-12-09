"""Word add-in: "Save to Vellum" and "Time and save" buttons inside Word.

Vellum serves the add-in itself (manifest + task pane), so there is nothing to host elsewhere.
Each PC installs it once with the small installer from Settings > Word add-in, which saves the
manifest and tells Word where it is (per user, no admin rights needed).

Word documents downloaded from Vellum carry a hidden property, CasebookDocId, so when the
document is saved back the add-in knows which matter and document it belongs to.
"""
import io
import re
import uuid
import zipfile
from xml.sax.saxutils import escape

ADDIN_ID = "5d0b7c2e-3c1f-4c55-9a51-ca5eb00c0a11"
PROP = "CasebookDocId"
CUSTOM_NS = "http://schemas.openxmlformats.org/officeDocument/2006/custom-properties"
VT_NS = "http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes"
FMTID = "{D5CDD505-2E9C-101B-9397-08002B2CF9AE}"


def manifest(base: str) -> str:
    base = base.rstrip("/")
    b = escape(base)
    from . import db
    firm = escape(db.setting("firm_name", "") or "Vellum")
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<OfficeApp xmlns="http://schemas.microsoft.com/office/appforoffice/1.1"
  xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
  xmlns:bt="http://schemas.microsoft.com/office/officeappbasictypes/1.0"
  xmlns:ov="http://schemas.microsoft.com/office/taskpaneappversionoverrides" xsi:type="TaskPaneApp">
  <Id>{ADDIN_ID}</Id>
  <Version>1.0.0.0</Version>
  <ProviderName>{firm}</ProviderName>
  <DefaultLocale>en-GB</DefaultLocale>
  <DisplayName DefaultValue="Vellum"/>
  <Description DefaultValue="Save documents to their matter in Vellum, and record the time spent."/>
  <IconUrl DefaultValue="{b}/office/icon-32.png"/>
  <HighResolutionIconUrl DefaultValue="{b}/office/icon-80.png"/>
  <SupportUrl DefaultValue="{b}/"/>
  <AppDomains><AppDomain>{b}</AppDomain></AppDomains>
  <Hosts><Host Name="Document"/></Hosts>
  <Requirements><Sets DefaultMinVersion="1.1"><Set Name="WordApi" MinVersion="1.3"/></Sets></Requirements>
  <DefaultSettings><SourceLocation DefaultValue="{b}/office/taskpane.html"/></DefaultSettings>
  <Permissions>ReadWriteDocument</Permissions>
  <VersionOverrides xmlns="http://schemas.microsoft.com/office/taskpaneappversionoverrides" xsi:type="VersionOverridesV1_0">
    <Hosts>
      <Host xsi:type="Document">
        <DesktopFormFactor>
          <GetStarted>
            <Title resid="Title"/><Description resid="Desc"/><LearnMoreUrl resid="Home"/>
          </GetStarted>
          <ExtensionPoint xsi:type="PrimaryCommandSurface">
            <OfficeTab id="TabHome">
              <Group id="Casebook.Group">
                <Label resid="Title"/>
                <Icon><bt:Image size="16" resid="Icon16"/><bt:Image size="32" resid="Icon32"/><bt:Image size="80" resid="Icon80"/></Icon>
                <Control xsi:type="Button" id="Casebook.Save">
                  <Label resid="SaveLabel"/>
                  <Supertip><Title resid="SaveLabel"/><Description resid="Desc"/></Supertip>
                  <Icon><bt:Image size="16" resid="Icon16"/><bt:Image size="32" resid="Icon32"/><bt:Image size="80" resid="Icon80"/></Icon>
                  <Action xsi:type="ShowTaskpane"><TaskpaneId>Casebook.Pane</TaskpaneId><SourceLocation resid="Pane"/></Action>
                </Control>
              </Group>
            </OfficeTab>
          </ExtensionPoint>
        </DesktopFormFactor>
      </Host>
    </Hosts>
    <Resources>
      <bt:Images>
        <bt:Image id="Icon16" DefaultValue="{b}/office/icon-16.png"/>
        <bt:Image id="Icon32" DefaultValue="{b}/office/icon-32.png"/>
        <bt:Image id="Icon80" DefaultValue="{b}/office/icon-80.png"/>
      </bt:Images>
      <bt:Urls>
        <bt:Url id="Pane" DefaultValue="{b}/office/taskpane.html"/>
        <bt:Url id="Home" DefaultValue="{b}/"/>
      </bt:Urls>
      <bt:ShortStrings>
        <bt:String id="Title" DefaultValue="Vellum"/>
        <bt:String id="SaveLabel" DefaultValue="Save to Vellum"/>
      </bt:ShortStrings>
      <bt:LongStrings>
        <bt:String id="Desc" DefaultValue="Save this document to its matter in Vellum and record your time."/>
      </bt:LongStrings>
    </Resources>
  </VersionOverrides>
</OfficeApp>
"""


def installer_cmd(base: str) -> str:
    """A double-click installer for one PC: saves the manifest and tells Word about it."""
    base = base.rstrip("/")
    return "\r\n".join([
        "@echo off",
        "echo Installing the Vellum buttons for Word...",
        'set "DEST=%LOCALAPPDATA%\\Casebook"',
        'if not exist "%DEST%" mkdir "%DEST%"',
        f'powershell -NoProfile -Command "Invoke-WebRequest -UseBasicParsing -Uri \'{base}/office/manifest.xml\' -OutFile \'%DEST%\\casebook-word.xml\'"',
        'if errorlevel 1 (echo Could not reach Vellum. Check the internet connection and try again. & pause & exit /b 1)',
        f'reg add "HKCU\\Software\\Microsoft\\Office\\16.0\\WEF\\Developer" /v "{ADDIN_ID}" /t REG_SZ /d "%DEST%\\casebook-word.xml" /f >nul',
        "echo.",
        "echo Done. Close Word completely and open it again.",
        "echo You will find 'Save to Vellum' on the Home tab (right-hand end).",
        "pause",
        "",
    ])


def stamp_docx(data: bytes, doc_id: int) -> bytes:
    """Add (or replace) the hidden CasebookDocId property in a .docx."""
    try:
        zin = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        return data
    names = zin.namelist()
    if "[Content_Types].xml" not in names or "_rels/.rels" not in names:
        return data
    custom = zin.read("docProps/custom.xml").decode("utf-8") if "docProps/custom.xml" in names else None
    prop = (f'<property fmtid="{FMTID}" pid="{{PID}}" name="{PROP}"><vt:lpwstr>{doc_id}</vt:lpwstr></property>')
    if custom:
        custom = re.sub(r'<property[^>]*name="' + PROP + r'"[^>]*>.*?</property>', "", custom, flags=re.S)
        pids = [int(p) for p in re.findall(r'pid="(\d+)"', custom)] or [1]
        custom = custom.replace("</Properties>", prop.replace("{PID}", str(max(pids) + 1)) + "</Properties>")
    else:
        custom = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
                  f'<Properties xmlns="{CUSTOM_NS}" xmlns:vt="{VT_NS}">{prop.replace("{PID}", "2")}</Properties>')
    ct = zin.read("[Content_Types].xml").decode("utf-8")
    if "/docProps/custom.xml" not in ct:
        ct = ct.replace("</Types>", '<Override PartName="/docProps/custom.xml" '
                        'ContentType="application/vnd.openxmlformats-officedocument.custom-properties+xml"/></Types>')
    rels = zin.read("_rels/.rels").decode("utf-8")
    if "docProps/custom.xml" not in rels:
        rels = rels.replace("</Relationships>", f'<Relationship Id="rId{uuid.uuid4().hex[:8]}" '
                            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/custom-properties" '
                            'Target="docProps/custom.xml"/></Relationships>')
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            if item.filename == "docProps/custom.xml":
                continue
            data_ = {"[Content_Types].xml": ct.encode(), "_rels/.rels": rels.encode()}.get(item.filename) or zin.read(item)
            zout.writestr(item, data_)
        zout.writestr("docProps/custom.xml", custom.encode())
    return out.getvalue()


def icon_png(size: int) -> bytes:
    """Cream 'V' on ink navy, matching Vellum's logo."""
    from PIL import Image, ImageDraw, ImageFont
    img = Image.new("RGBA", (size, size), (24, 42, 69, 255))
    d = ImageDraw.Draw(img)
    font = None
    for name in ("LiberationSerif-Regular.ttf", "times.ttf", "georgia.ttf", "DejaVuSerif.ttf"):
        try:
            font = ImageFont.truetype(name, int(size * 0.72))
            break
        except OSError:
            continue
    d.text((size / 2, size / 2), "V", fill=(239, 227, 194, 255), font=font or ImageFont.load_default(), anchor="mm")
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()
