#ifndef Stage
  #error Stage is required
#endif
#ifndef Output
  #error Output is required
#endif
[Setup]
AppId={{B3DB0C15-4A22-4BD4-9CB2-3B3E30F3B388}
AppName=NewsRS - interní prototyp
AppVersion=0.0.0.110
DefaultDirName={localappdata}\Programs\NewsRS-prototype
DefaultGroupName=NewsRS - interní prototyp
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#Output}
OutputBaseFilename=NewsRS-prototype-setup
Compression=lzma2
SolidCompression=yes
UninstallDisplayName=NewsRS - interní prototyp
[Files]
Source: "{#Stage}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
[Icons]
Name: "{group}\NewsRS - interní prototyp"; Filename: "{app}\NewsRS.cmd"; WorkingDir: "{app}"
