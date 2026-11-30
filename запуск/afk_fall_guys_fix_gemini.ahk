#Requires AutoHotkey v2.0
#SingleInstance Force

; ==========================================
; FALL GUYS — VISION AI + INDIVIDUAL MAP PROFILES
; Автостарт через 5-10 сек после запуска файла
; F10 = Пауза / Возобновление
; F11 = Полный выход из скрипта
; ==========================================

SetTitleMatchMode 2
CoordMode "Pixel", "Client"
CoordMode "Mouse", "Client"

global GameExe := "ahk_exe FallGuys_client_game.exe"
global FarmEnabled := false

; Жестко прописанные пути к вашей папке проекта
global ProjectRoot := "C:\Users\никита\Downloads\FallGuysVisionAI_MapDetection_v1\FallGuysVisionAI"
global StateFile := ProjectRoot "\state\match_state.json"
global ProfilesFile := ProjectRoot "\data\map_profiles.json"

; Координаты кнопок (1920x1080) для резервной проверки
global MenuPixelX := 1606
global MenuPixelY := 970
global MenuColor := 0x313131

global SpecLeftX := 1620
global SpecRightX := 1790
global SpecY := 1020
global SpecColor := 0x1E1E1E

; Счетчики и таймеры сессии
global GamesPlayed := 0
global SessionEndTime := 0
global IsFirstRun := true
global LastStateChange := 0
global LastTrackedStatus := ""

; Параметры по умолчанию (если карта еще не распознана)
global DefMinMove := 750
global DefMaxMove := 1500
global DefJumpChance := 60
global DefMinPause := 150
global DefMaxPause := 350
global DefDirs := ["w", "w", "wa", "wd", "a", "d"]

; АВТОСТАРТ ПРИ ЗАПУСКЕ СКРИПТА
StartFarm()

F10::
{
    global FarmEnabled
    if FarmEnabled
    {
        FarmEnabled := false
        SetTimer VisionFarmLoop, 0
        ReleaseKeys()
        ShowTip("AFK FARM: ОСТАНОВЛЕН вручную", 2500)
    }
    else
    {
        StartFarm()
    }
}

F11::
{
    global FarmEnabled
    FarmEnabled := false
    SetTimer VisionFarmLoop, 0
    ReleaseKeys()
    ExitApp
}

StartFarm()
{
    global FarmEnabled, GameExe, GamesPlayed, SessionEndTime, IsFirstRun, LastStateChange

    if !WinExist(GameExe)
    {
        FarmEnabled := false
        ShowTip("ОШИБКА: Fall Guys не найден! Запустите игру и нажмите F10.", 4500)
        return
    }

    FarmEnabled := true
    GamesPlayed := 0
    IsFirstRun := true
    LastStateChange := A_TickCount

    ; Таймер автовыключения 8-12 часов
    SessionDuration := Random(28800000, 43200000)
    SessionEndTime := A_TickCount + SessionDuration
    HoursTotal := Round(SessionDuration / 3600000, 1)

    ; Автостарт через 5-10 секунд
    StartDelay := Random(5000, 10000)
    StartSec := Round(StartDelay / 1000, 1)

    ShowTip("Скрипт ЗАПУЩЕН! Старт через " StartSec " сек... (Лимит: " HoursTotal " ч.)", 4500)
    SleepWithCheck(StartDelay)

    if FarmEnabled
    {
        VisionFarmLoop()
        SetTimer VisionFarmLoop, 250
    }
}

VisionFarmLoop()
{
    global FarmEnabled, GameExe, GamesPlayed, SessionEndTime, IsFirstRun
    global LastStateChange, LastTrackedStatus, MenuPixelX, MenuPixelY

    if !FarmEnabled
        return

    ; Проверка лимита 8-12 часов
    if (A_TickCount >= SessionEndTime)
    {
        FarmEnabled := false
        SetTimer VisionFarmLoop, 0
        ReleaseKeys()
        ShowTip("Таймер (8-12 ч.) истек! Фарм автоматически ОСТАНОВЛЕН.", 7000)
        return
    }

    if !WinExist(GameExe)
    {
        ReleaseKeys()
        return
    }

    ; Читаем состояние от Python Vision AI
    state := ReadMatchState()
    status := state.status
    mapId := state.map_id
    category := state.category

    ; Резервная проверка ключевых экранов на случай задержки OCR
    if IsLobbyPixel()
        status := "lobby"
    else if IsRewardsPixel()
        status := "rewards"
    else if IsSpectatorPixel()
        status := "spectator"

    if (status != LastTrackedStatus)
    {
        LastTrackedStatus := status
        LastStateChange := A_TickCount
    }

    ; --- 1. ЛОББИ (СЧЕТЧИК 5/5 И ПЕРЕРЫВЫ) ---
    if (status = "lobby")
    {
        ReleaseKeys()
        if IsFirstRun
        {
            IsFirstRun := false
            GamesPlayed := 1
            ShowTip("Запуск 1-й игры (1/5)...", 3000)
        }
        else
        {
            GamesPlayed++
            if (GamesPlayed > 5)
            {
                ShowTip("Сыграно 5/5 игр! Перерыв 1 минута...", 5000)
                GamesPlayed := 1
                SleepWithCheck(60000) ; Перерыв 1 минута после 5/5 игр
            }
            else
            {
                ShowTip("В лобби (Игра " GamesPlayed "/5). Старт через 10 сек...", 4000)
                SleepWithCheck(10000) ; Пауза 10 секунд между играми
            }
        }

        if (!FarmEnabled || A_TickCount >= SessionEndTime)
            return

        ControlClick "x" MenuPixelX " y" MenuPixelY, GameExe, , "Left", 1, "NA"
        Sleep 250
        SendKeySafe("Space", 120)
        SleepWithCheck(6000)
        return
    }

    ; --- 2. ЭКРАН НАГРАД (ВЫХОД ЧЕРЕЗ ESCAPE, ЧТОБЫ НЕ НАЖАТЬ "ЗАНОВО") ---
    if (status = "rewards")
    {
        ReleaseKeys()
        ShowTip("Экран наград (" (mapId != "" ? mapId : "матч") "). Выход в лобби...", 2500)
        SendKeySafe("Space", 100)
        Sleep 400
        SendKeySafe("Escape", 120)
        SleepWithCheck(2500)
        return
    }

    ; --- 3. ВЫБЫВАНИЕ ИЛИ РЕЖИМ НАБЛЮДАТЕЛЯ ---
    if (status = "eliminated" || status = "spectator")
    {
        ReleaseKeys()
        ShowTip("Выбывание! Выход из матча...", 2500)
        SendKeySafe("Escape", 120)
        Sleep 800
        SendKeySafe("Enter", 120)
        SleepWithCheck(3000)
        return
    }

    ; --- 4. ОЧЕРЕДЬ, ПРЕВЬЮ КАРТЫ, ОБРАТНЫЙ ОТСЧЕТ ИЛИ ПРОХОЖДЕНИЕ ---
    if (status = "queue" || status = "map_preview" || status = "countdown" || status = "qualified")
    {
        ReleaseKeys()
        if (status = "map_preview" && mapId != "")
            ShowTip("Карта: " mapId " [" category "]", 1500)
        Sleep 300
        return
    }

    ; --- ЗАЩИТА ОТ ЗАВИСАНИЯ (ПЕРЕКРЫТИЕ ОКНА СПИСКОМ ИГРОКОВ > 4 МИН) ---
    if (A_TickCount - LastStateChange > 240000)
    {
        ReleaseKeys()
        ShowTip("Перекрытие интерфейса! Нажимаю Escape...", 3000)
        SendKeySafe("Escape", 120)
        Sleep 1000
        LastStateChange := A_TickCount
        return
    }

    ; --- 5. АКТИВНЫЙ РАУНД: ИНДИВИДУАЛЬНЫЙ ПРОФИЛЬ ПОД КАРТУ ---
    if (status = "active" || status = "unknown")
    {
        profile := GetMapProfile(mapId, category)
        ExecuteProfileMovement(profile)
    }
}

ExecuteProfileMovement(profile)
{
    global FarmEnabled, GameExe

    if (!FarmEnabled || !WinExist(GameExe))
        return

    ReleaseKeys()

    dirs := profile.dirs
    chosenDir := dirs[Random(1, dirs.Length)]

    if WinActive(GameExe)
    {
        for key in StrSplit(chosenDir)
            Send "{" key " down}"
    }
    else
    {
        for key in StrSplit(chosenDir)
            ControlSend "{" key " down}", , GameExe
    }

    SleepWithCheck(Random(profile.min_move, profile.max_move))
    ReleaseKeys()

    if (!FarmEnabled || IsLobbyPixel() || IsRewardsPixel() || IsSpectatorPixel())
        return

    if (Random(1, 100) <= profile.jump_chance)
    {
        SendKeySafe("Space", Random(150, 300))
    }

    SleepWithCheck(Random(profile.min_pause, profile.max_pause))
}

ReadMatchState()
{
    global StateFile
    res := {status: "unknown", map_id: "", category: ""}
    if !FileExist(StateFile)
        return res

    try
    {
        raw := FileRead(StateFile, "UTF-8")
        if RegExMatch(raw, '"status"\s*:\s*"([^"]+)"', &mStatus)
            res.status := mStatus[1]
        if RegExMatch(raw, '"map_id"\s*:\s*"([^"]+)"', &mMap)
            res.map_id := mMap[1]
        if RegExMatch(raw, '"category"\s*:\s*"([^"]+)"', &mCat)
            res.category := mCat[1]
    }
    return res
}

GetMapProfile(mapId, category)
{
    global ProfilesFile, DefMinMove, DefMaxMove, DefJumpChance, DefMinPause, DefMaxPause, DefDirs

    prof := {
        min_move: DefMinMove,
        max_move: DefMaxMove,
        jump_chance: DefJumpChance,
        min_pause: DefMinPause,
        max_pause: DefMaxPause,
        dirs: DefDirs
    }

    if !FileExist(ProfilesFile)
        return prof

    try
    {
        raw := FileRead(ProfilesFile, "UTF-8")
        block := ""

        if (mapId != "" && RegExMatch(raw, 's)"' mapId '"\s*:\s*\{([^}]+)\}', &mMapBlock))
            block := mMapBlock[1]
        else if (category != "" && RegExMatch(raw, 's)"' category '"\s*:\s*\{([^}]+)\}', &mCatBlock))
            block := mCatBlock[1]

        if (block != "")
        {
            if RegExMatch(block, '"min_move"\s*:\s*(\d+)', &v)
                prof.min_move := Integer(v[1])
            if RegExMatch(block, '"max_move"\s*:\s*(\d+)', &v)
                prof.max_move := Integer(v[1])
            if RegExMatch(block, '"jump_chance"\s*:\s*(\d+)', &v)
                prof.jump_chance := Integer(v[1])
            if RegExMatch(block, '"min_pause"\s*:\s*(\d+)', &v)
                prof.min_pause := Integer(v[1])
            if RegExMatch(block, '"max_pause"\s*:\s*(\d+)', &v)
                prof.max_pause := Integer(v[1])
            if RegExMatch(block, '"dirs"\s*:\s*\[([^\]]+)\]', &v)
            {
                parsedDirs := []
                pos := 1
                while pos := RegExMatch(v[1], '"([^"]+)"', &dMatch, pos)
                {
                    parsedDirs.Push(dMatch[1])
                    pos += StrLen(dMatch[0])
                }
                if (parsedDirs.Length > 0)
                    prof.dirs := parsedDirs
            }
        }
    }
    return prof
}

IsLobbyPixel()
{
    global MenuPixelX, MenuPixelY, MenuColor
    try
        return IsColorMatch(PixelGetColor(MenuPixelX, MenuPixelY), MenuColor, 35)
    catch
        return false
}

IsRewardsPixel()
{
    try
        return IsColorMatch(PixelGetColor(1680, 900), 0x59D102, 45)
    catch
        return false
}

IsSpectatorPixel()
{
    global SpecLeftX, SpecRightX, SpecY, SpecColor
    try
    {
if IsColorMatch(PixelGetColor(960, 200), 0x36B5F5, 45)
return false
pLeft := PixelGetColor(SpecLeftX, SpecY)
pRight := PixelGetColor(SpecRightX, SpecY)
return (IsColorMatch(pLeft, SpecColor, 30) && IsColorMatch(pRight, SpecColor, 30))
}
catch
return false
}
SendKeySafe(KeyName, HoldTime)
{
global GameExe, FarmEnabled
if (!FarmEnabled || !WinExist(GameExe))
return
if WinActive(GameExe)
{
Send "{" KeyName " down}"
SleepWithCheck(HoldTime)
Send "{" KeyName " up}"
}
else
{
ControlSend "{" KeyName " down}", , GameExe
SleepWithCheck(HoldTime)
ControlSend "{" KeyName " up}", , GameExe
}
}
ReleaseKeys()
{
global GameExe
for key in ["w", "a", "s", "d", "Space"]
{
Send "{" key " up}"
if WinExist(GameExe)
ControlSend "{" key " up}", , GameExe
}
}
SleepWithCheck(Duration)
{
global FarmEnabled, GameExe, SessionEndTime
EndTime := A_TickCount + Duration
while (A_TickCount < EndTime)
{
if (!FarmEnabled || !WinExist(GameExe) || A_TickCount >= SessionEndTime)
break
Sleep 150
}
}
IsColorMatch(Color1, Color2, Tol)
{
R1 := (Color1 >> 16) & 0xFF, G1 := (Color1 >> 8) & 0xFF, B1 := Color1 & 0xFF
R2 := (Color2 >> 16) & 0xFF, G2 := (Color2 >> 8) & 0xFF, B2 := Color2 & 0xFF
return (Abs(R1 - R2) <= Tol && Abs(G1 - G2) <= Tol && Abs(B1 - B2) <= Tol)
}
ShowTip(Text, Duration)
{
ToolTip Text
SetTimer () => ToolTip(), -Duration
}