"""قاعدة مسارات تخزينات الألعاب الشهيرة (من معرفتي، ممكن مسار يختلف حسب إصدار اللعبة).
البرنامج بيتأكد إن المسار موجود فعلاً على جهازك، فاللي مش مسطّب مبيظهرش. اللي مش هنا: "اكتشاف ذكي" أو إضافة يدوي.
"""


def G(id, name, paths, appid=None):
    return {"id": id, "name": name, "paths": paths if isinstance(paths, list) else [paths], "appid": appid}


GAMES = [
    G("eldenring", "Elden Ring", "{APPDATA}/EldenRing", 1245620),
    G("sekiro", "Sekiro: Shadows Die Twice", "{APPDATA}/Sekiro", 814380),
    G("ds3", "Dark Souls III", "{APPDATA}/DarkSoulsIII", 374320),
    G("ds2", "Dark Souls II: SotFS", "{APPDATA}/DarkSoulsII", 335300),
    G("dsr", "Dark Souls Remastered", "{DOCUMENTS}/NBGI/DARK SOULS REMASTERED", 570940),
    G("gtav", "Grand Theft Auto V", "{DOCUMENTS}/Rockstar Games/GTA V/Profiles", 271590),
    G("rdr2", "Red Dead Redemption 2", "{DOCUMENTS}/Rockstar Games/Red Dead Redemption 2/Profiles", 1174180),
    G("gtasa", "GTA: San Andreas", "{DOCUMENTS}/GTA San Andreas User Files", 12120),
    G("skyrimse", "Skyrim Special Edition", ["{DOCUMENTS}/My Games/Skyrim Special Edition/Saves", "{DOCUMENTS}/My Games/Skyrim Special Edition"], 489830),
    G("skyrim", "Skyrim", "{DOCUMENTS}/My Games/Skyrim/Saves", 72850),
    G("fallout4", "Fallout 4", "{DOCUMENTS}/My Games/Fallout4/Saves", 377160),
    G("falloutnv", "Fallout: New Vegas", "{DOCUMENTS}/My Games/FalloutNV/Saves", 22380),
    G("witcher3", "The Witcher 3", "{DOCUMENTS}/The Witcher 3/gamesaves", 292030),
    G("cyberpunk", "Cyberpunk 2077", "{SAVEDGAMES}/CD Projekt Red/Cyberpunk 2077", 1091500),
    G("bg3", "Baldur's Gate 3", "{LOCALAPPDATA}/Larian Studios/Baldur's Gate 3/PlayerProfiles", 1086940),
    G("hogwarts", "Hogwarts Legacy", "{LOCALAPPDATA}/Hogwarts Legacy/Saved/SaveGames", 990080),
    G("palworld", "Palworld", "{LOCALAPPDATA}/Pal/Saved/SaveGames", 1623730),
    G("wukong", "Black Myth: Wukong", "{LOCALAPPDATA}/b1/Saved/SaveGames", 2358720),
    G("sifu", "Sifu", "{LOCALAPPDATA}/Sifu/Saved/SaveGames", 2138710),
    G("control", "Control", "{LOCALAPPDATA}/Remedy/Control", 870780),
    G("stardew", "Stardew Valley", "{APPDATA}/StardewValley/Saves", 413150),
    G("terraria", "Terraria", "{DOCUMENTS}/My Games/Terraria", 105600),
    G("minecraft", "Minecraft (Java)", "{APPDATA}/.minecraft/saves"),
    G("valheim", "Valheim", "{LOCALLOW}/IronGate/Valheim", 892970),
    G("hollowknight", "Hollow Knight", "{LOCALLOW}/Team Cherry/Hollow Knight", 367520),
    G("hades", "Hades", "{SAVEDGAMES}/Hades", 1145360),
    G("hades2", "Hades II", "{SAVEDGAMES}/Hades II", 1145350),
    G("cuphead", "Cuphead", "{APPDATA}/Cuphead", 268910),
    G("dishonored2", "Dishonored 2", "{SAVEDGAMES}/Arkane Studios/Dishonored2", 403640),
    G("doometernal", "DOOM Eternal", "{SAVEDGAMES}/id Software/DOOMEternal", 782330),
    G("mele", "Mass Effect Legendary Edition", "{DOCUMENTS}/BioWare/Mass Effect Legendary Edition/Save", 1328670),
    G("sims4", "The Sims 4", "{DOCUMENTS}/Electronic Arts/The Sims 4/saves", 1222670),
    G("ubisoft", "Ubisoft Connect (Assassin's Creed وغيره)", "{PF86}/Ubisoft/Ubisoft Game Launcher/savegames"),
]
