param(
    [string]$DnlibPath = $env:DNLIB_PATH,
    [string]$MateEngineDir = $env:MATEENGINE_DIR
)

$ErrorActionPreference = "Stop"

$repoRoot = Split-Path -Parent $PSScriptRoot
$studioCfgPath = Join-Path $repoRoot "studio_config.json"
$cfgPath = Join-Path $repoRoot "config.json"
$studioCfg = $null
$cfg = $null
if (Test-Path $studioCfgPath) {
    try { $studioCfg = Get-Content -Path $studioCfgPath -Raw | ConvertFrom-Json } catch { }
}
if (Test-Path $cfgPath) {
    try { $cfg = Get-Content -Path $cfgPath -Raw | ConvertFrom-Json } catch { }
}
$envMap = @{}
$envPath = Join-Path $repoRoot ".env"
if (Test-Path $envPath) {
    Get-Content -Path $envPath | ForEach-Object {
        if ($_ -match '^\s*([^#][^=]+?)\s*=\s*(.*)\s*$') {
            $envMap[$matches[1].Trim()] = $matches[2].Trim()
        }
    }
}

if ([string]::IsNullOrWhiteSpace($DnlibPath)) {
    $bundledDnlib = Join-Path $repoRoot "bin\dnlib.dll"
    if ($envMap.ContainsKey("DNLIB_PATH") -and $envMap["DNLIB_PATH"] -and (Test-Path $envMap["DNLIB_PATH"])) { $DnlibPath = $envMap["DNLIB_PATH"] }
    elseif (Test-Path $bundledDnlib) { $DnlibPath = $bundledDnlib }
    elseif ($studioCfg -and $studioCfg.paths -and $studioCfg.paths.dnlib_path -and (Test-Path $studioCfg.paths.dnlib_path)) { $DnlibPath = [string]$studioCfg.paths.dnlib_path }
    elseif ($cfg -and $cfg.dnlib_path -and (Test-Path $cfg.dnlib_path)) { $DnlibPath = [string]$cfg.dnlib_path }
    else { $DnlibPath = Join-Path $PSScriptRoot "dnlib.dll" }
}
if ([string]::IsNullOrWhiteSpace($MateEngineDir)) {
    if ($envMap.ContainsKey("MATEENGINE_DIR") -and $envMap["MATEENGINE_DIR"]) { $MateEngineDir = $envMap["MATEENGINE_DIR"] }
    elseif ($studioCfg -and $studioCfg.paths -and $studioCfg.paths.mateengine_dir) { $MateEngineDir = [string]$studioCfg.paths.mateengine_dir }
    elseif ($cfg -and $cfg.mateengine_dir) { $MateEngineDir = [string]$cfg.mateengine_dir }
    else { $MateEngineDir = Split-Path -Parent (Split-Path -Parent $repoRoot) }
}

if (-not (Test-Path $DnlibPath)) {
    throw "dnlib.dll not found at '$DnlibPath'. Pass -DnlibPath or set DNLIB_PATH in .env / config.json."
}
$managedDir = Join-Path $MateEngineDir "MateEngineX_Data\Managed"
if (-not (Test-Path $managedDir)) {
    throw "MateEngine Managed directory not found at '$managedDir'. Pass -MateEngineDir or set MATEENGINE_DIR in .env / config.json."
}

Add-Type -Path $DnlibPath
$origDll = Join-Path $managedDir "Assembly-CSharp.dll.orig"
$beforePatchDll = Join-Path $managedDir "Assembly-CSharp.dll.before_patch"
$targetDll = Join-Path $managedDir "Assembly-CSharp.dll"
$corePath = Join-Path $managedDir "UnityEngine.CoreModule.dll"

if (-not (Test-Path $origDll)) {
    if (Test-Path $beforePatchDll) {
        Copy-Item -Path $beforePatchDll -Destination $origDll -Force
        Write-Host "Step 0: Saved clean backup Assembly-CSharp.dll.orig from Assembly-CSharp.dll.before_patch."
    } elseif (Test-Path $targetDll) {
        Copy-Item -Path $targetDll -Destination $origDll -Force
        Write-Host "Step 0: Saved clean backup Assembly-CSharp.dll.orig from Assembly-CSharp.dll."
    } else {
        throw "No clean Assembly-CSharp.dll found in '$managedDir'."
    }
}
$srcDll = $origDll

Write-Host "Step 1: Restoring & loading clean base Assembly-CSharp.dll.orig..."
$mod = [dnlib.DotNet.ModuleDefMD]::Load($srcDll)
$coreMod = [dnlib.DotNet.ModuleDefMD]::Load($corePath)

$allTypes = New-Object System.Collections.Generic.List[dnlib.DotNet.TypeDef]
foreach ($t in $mod.Types) {
    $allTypes.Add($t)
    if ($t.NestedTypes) {
        foreach ($nt in $t.NestedTypes) {
            $allTypes.Add($nt)
        }
    }
}

$bridge = $mod.Find("MateEngineBridge", $true)
if ($null -eq $bridge) {
    # MateEngine 4.0.0+ fallback: search by class name, HandleChat/ProcessChatMessage method, or ChatRequest owner
    $bridge = $allTypes | Where-Object {
        $_.Name -eq "MateEngineBridge" -or $_.FullName -like "*MateEngineBridge*"
    } | Select-Object -First 1
}
if ($null -eq $bridge) {
    $chatReqAny = $allTypes | Where-Object { $_.Name -eq "ChatRequest" } | Select-Object -First 1
    if ($null -ne $chatReqAny -and $null -ne $chatReqAny.DeclaringType) {
        $bridge = $chatReqAny.DeclaringType
    }
}
if ($null -eq $bridge) {
    $bridge = $allTypes | Where-Object {
        $_.FindMethod("HandleChat") -ne $null -or
        $_.FindMethod("ProcessChatMessage") -ne $null -or
        $_.FindMethod("RouteRequest") -ne $null
    } | Select-Object -First 1
}

$chatReq = $null
if ($null -ne $bridge -and $bridge.NestedTypes) {
    $chatReq = $bridge.NestedTypes | Where-Object { $_.Name -eq "ChatRequest" } | Select-Object -First 1
}
if ($null -eq $chatReq) {
    $chatReq = $allTypes | Where-Object { $_.Name -eq "ChatRequest" } | Select-Object -First 1
}

Write-Host ("[DIAG] Loaded module: {0} ({1} types including nested)" -f $mod.Name, $allTypes.Count)
Write-Host ("[DIAG] Resolved bridge type : {0}" -f ($(if ($null -ne $bridge) { $bridge.FullName } else { "<NOT FOUND>" })))
Write-Host ("[DIAG] Resolved ChatRequest : {0}" -f ($(if ($null -ne $chatReq) { $chatReq.FullName } else { "<NOT FOUND>" })))

if ($null -eq $bridge -or $null -eq $chatReq) {
    Write-Host ""
    Write-Host "[ERROR] Could not locate MateEngineBridge and/or ChatRequest in '$srcDll'."
    Write-Host "        You appear to be running vanilla GitHub MateEngine 4.0.0 or Steam 5.1.5+,"
    Write-Host "        neither of which contains the SillyTavern bridge classes (unsupported)."
    Write-Host "        Please install LazyCodingKing/MateEngine-Sillytavern (MateEngine3.2win) via"
    Write-Host "        the Setup Wizard or download it from:"
    Write-Host "        https://github.com/LazyCodingKing/MateEngine-Sillytavern/releases/tag/MateEngine3.2win"
    $candidates = $allTypes | Where-Object {
        $_.Name -match "Bridge|Chat|Request|MateEngine" -or
        $_.FullName -match "Bridge|ChatRequest|MateEngine"
    } | ForEach-Object { $_.FullName } | Sort-Object -Unique | Select-Object -First 40

    if ($candidates) {
        Write-Host "[DIAG] Candidate types matching Bridge/Chat/Request/MateEngine:"
        foreach ($cName in $candidates) {
            Write-Host "  - $cName"
        }
    } else {
        Write-Host "[DIAG] No candidate types matched Bridge/Chat/Request/MateEngine."
    }
    exit 1
}

$bridgeFullName = $bridge.FullName

# Add fields to ChatRequest
$stringSig = $mod.CorLibTypes.String
$boolSig = $mod.CorLibTypes.Boolean

if (-not ($chatReq.Fields | Where-Object { $_.Name -eq "message" })) {
    $chatReq.Fields.Add((New-Object dnlib.DotNet.FieldDefUser("message", (New-Object dnlib.DotNet.FieldSig($stringSig)), [dnlib.DotNet.FieldAttributes]"Public")))
    Write-Host "  Added field 'message'"
}
if (-not ($chatReq.Fields | Where-Object { $_.Name -eq "sender" })) {
    $chatReq.Fields.Add((New-Object dnlib.DotNet.FieldDefUser("sender", (New-Object dnlib.DotNet.FieldSig($stringSig)), [dnlib.DotNet.FieldAttributes]"Public")))
    Write-Host "  Added field 'sender'"
}
if (-not ($chatReq.Fields | Where-Object { $_.Name -eq "is_bubble" })) {
    $chatReq.Fields.Add((New-Object dnlib.DotNet.FieldDefUser("is_bubble", (New-Object dnlib.DotNet.FieldSig($boolSig)), [dnlib.DotNet.FieldAttributes]"Public")))
    Write-Host "  Added field 'is_bubble'"
}
if (-not ($chatReq.Fields | Where-Object { $_.Name -eq "add_to_chat" })) {
    $chatReq.Fields.Add((New-Object dnlib.DotNet.FieldDefUser("add_to_chat", (New-Object dnlib.DotNet.FieldSig($boolSig)), [dnlib.DotNet.FieldAttributes]"Public")))
    Write-Host "  Added field 'add_to_chat'"
}

Write-Host "Step 2: Patching HandleChat fallback normalization..."
$handleChat = $bridge.FindMethod("HandleChat")
$displayClass = $null
$dataField = $null
if ($bridge.NestedTypes) {
    foreach ($nt in $bridge.NestedTypes) {
        $candField = $nt.Fields | Where-Object {
            $_.Name -eq "data" -and $_.FieldType -and $_.FieldType.TypeName -eq $chatReq.Name
        } | Select-Object -First 1
        if ($null -ne $candField) {
            $displayClass = $nt
            $dataField = $candField
            break
        }
    }
}

$textField = $chatReq.Fields | Where-Object { $_.Name -eq "text" } | Select-Object -First 1
$messageField = $chatReq.Fields | Where-Object { $_.Name -eq "message" } | Select-Object -First 1
$charNameField = $chatReq.Fields | Where-Object { $_.Name -eq "characterName" } | Select-Object -First 1
$senderField = $chatReq.Fields | Where-Object { $_.Name -eq "sender" } | Select-Object -First 1
$showBubbleField = $chatReq.Fields | Where-Object { $_.Name -eq "showBubble" } | Select-Object -First 1
$isBubbleField = $chatReq.Fields | Where-Object { $_.Name -eq "is_bubble" } | Select-Object -First 1
$addToChatField = $chatReq.Fields | Where-Object { $_.Name -eq "add_to_chat" } | Select-Object -First 1

$isNullOrEmpty = $null
$step2InsertIdx = -1
if ($null -ne $handleChat -and $handleChat.HasBody) {
    $hcInsts = $handleChat.Body.Instructions
    $isNullOrEmptyInst = $hcInsts | Where-Object {
        $_.Operand -ne $null -and $_.Operand.ToString() -match "IsNullOrEmpty"
    } | Select-Object -First 1
    if ($null -ne $isNullOrEmptyInst) {
        $isNullOrEmpty = $isNullOrEmptyInst.Operand
    } else {
        $strIsNull = [string].GetMethod("IsNullOrEmpty", [type[]]@([string]))
        if ($null -ne $strIsNull) { $isNullOrEmpty = $mod.Import($strIsNull) }
    }
    # Locate first instruction after storing ChatRequest into display-class `data` field
    for ($i = 0; $i -lt $hcInsts.Count; $i++) {
        if ($hcInsts[$i].OpCode -eq [dnlib.DotNet.Emit.OpCodes]::Stfld -and
            $null -ne $dataField -and $hcInsts[$i].Operand -eq $dataField) {
            $step2InsertIdx = $i + 1
            break
        }
    }
    if ($step2InsertIdx -lt 0 -and $hcInsts.Count -gt 9) {
        $step2InsertIdx = 9
    }
}

if (
    $null -eq $handleChat -or -not $handleChat.HasBody -or
    $null -eq $displayClass -or $null -eq $dataField -or
    $null -eq $isNullOrEmpty -or $step2InsertIdx -lt 0 -or
    $step2InsertIdx -ge $handleChat.Body.Instructions.Count -or
    $null -eq $textField -or $null -eq $messageField -or
    $null -eq $charNameField -or $null -eq $senderField -or
    $null -eq $showBubbleField -or $null -eq $isBubbleField -or $null -eq $addToChatField
) {
    Write-Host "[WARN] [SKIP] Step 2: HandleChat / DisplayClass(data: ChatRequest) layout differs in this MateEngine build."
} else {
    Write-Host ("[DIAG] Step 2 display class: {0} | insertIdx={1}" -f $displayClass.FullName, $step2InsertIdx)
    $lblCheckSender = [dnlib.DotNet.Emit.OpCodes]::Ldloc_0.ToInstruction()
    $lblCheckBubble = [dnlib.DotNet.Emit.OpCodes]::Ldloc_0.ToInstruction()
    $lblSetBubble = [dnlib.DotNet.Emit.OpCodes]::Ldloc_0.ToInstruction()
    $lblDone = $handleChat.Body.Instructions[$step2InsertIdx]

    $normInsts = New-Object System.Collections.Generic.List[dnlib.DotNet.Emit.Instruction]

    # Part 1: text fallback to message
    $normInsts.Add([dnlib.DotNet.Emit.OpCodes]::Ldloc_0.ToInstruction())
    $normInsts.Add([dnlib.DotNet.Emit.OpCodes]::Ldfld.ToInstruction($dataField))
    $normInsts.Add([dnlib.DotNet.Emit.OpCodes]::Ldfld.ToInstruction($textField))
    $normInsts.Add([dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Call, [dnlib.DotNet.IMethod]$isNullOrEmpty))
    $normInsts.Add([dnlib.DotNet.Emit.OpCodes]::Brfalse.ToInstruction($lblCheckSender))

    $normInsts.Add([dnlib.DotNet.Emit.OpCodes]::Ldloc_0.ToInstruction())
    $normInsts.Add([dnlib.DotNet.Emit.OpCodes]::Ldfld.ToInstruction($dataField))
    $normInsts.Add([dnlib.DotNet.Emit.OpCodes]::Ldfld.ToInstruction($messageField))
    $normInsts.Add([dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Call, [dnlib.DotNet.IMethod]$isNullOrEmpty))
    $normInsts.Add([dnlib.DotNet.Emit.OpCodes]::Brtrue.ToInstruction($lblCheckSender))

    $normInsts.Add([dnlib.DotNet.Emit.OpCodes]::Ldloc_0.ToInstruction())
    $normInsts.Add([dnlib.DotNet.Emit.OpCodes]::Ldfld.ToInstruction($dataField))
    $normInsts.Add([dnlib.DotNet.Emit.OpCodes]::Ldloc_0.ToInstruction())
    $normInsts.Add([dnlib.DotNet.Emit.OpCodes]::Ldfld.ToInstruction($dataField))
    $normInsts.Add([dnlib.DotNet.Emit.OpCodes]::Ldfld.ToInstruction($messageField))
    $normInsts.Add([dnlib.DotNet.Emit.OpCodes]::Stfld.ToInstruction($textField))

    # Part 2: characterName fallback to sender
    $normInsts.Add($lblCheckSender)
    $normInsts.Add([dnlib.DotNet.Emit.OpCodes]::Ldfld.ToInstruction($dataField))
    $normInsts.Add([dnlib.DotNet.Emit.OpCodes]::Ldfld.ToInstruction($charNameField))
    $normInsts.Add([dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Call, [dnlib.DotNet.IMethod]$isNullOrEmpty))
    $normInsts.Add([dnlib.DotNet.Emit.OpCodes]::Brfalse.ToInstruction($lblCheckBubble))

    $normInsts.Add([dnlib.DotNet.Emit.OpCodes]::Ldloc_0.ToInstruction())
    $normInsts.Add([dnlib.DotNet.Emit.OpCodes]::Ldfld.ToInstruction($dataField))
    $normInsts.Add([dnlib.DotNet.Emit.OpCodes]::Ldfld.ToInstruction($senderField))
    $normInsts.Add([dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Call, [dnlib.DotNet.IMethod]$isNullOrEmpty))
    $normInsts.Add([dnlib.DotNet.Emit.OpCodes]::Brtrue.ToInstruction($lblCheckBubble))

    $normInsts.Add([dnlib.DotNet.Emit.OpCodes]::Ldloc_0.ToInstruction())
    $normInsts.Add([dnlib.DotNet.Emit.OpCodes]::Ldfld.ToInstruction($dataField))
    $normInsts.Add([dnlib.DotNet.Emit.OpCodes]::Ldloc_0.ToInstruction())
    $normInsts.Add([dnlib.DotNet.Emit.OpCodes]::Ldfld.ToInstruction($dataField))
    $normInsts.Add([dnlib.DotNet.Emit.OpCodes]::Ldfld.ToInstruction($senderField))
    $normInsts.Add([dnlib.DotNet.Emit.OpCodes]::Stfld.ToInstruction($charNameField))

    # Part 3: showBubble fallback to is_bubble || add_to_chat
    $normInsts.Add($lblCheckBubble)
    $normInsts.Add([dnlib.DotNet.Emit.OpCodes]::Ldfld.ToInstruction($dataField))
    $normInsts.Add([dnlib.DotNet.Emit.OpCodes]::Ldfld.ToInstruction($showBubbleField))
    $normInsts.Add([dnlib.DotNet.Emit.OpCodes]::Brtrue.ToInstruction($lblDone))

    $normInsts.Add([dnlib.DotNet.Emit.OpCodes]::Ldloc_0.ToInstruction())
    $normInsts.Add([dnlib.DotNet.Emit.OpCodes]::Ldfld.ToInstruction($dataField))
    $normInsts.Add([dnlib.DotNet.Emit.OpCodes]::Ldfld.ToInstruction($isBubbleField))
    $normInsts.Add([dnlib.DotNet.Emit.OpCodes]::Brtrue.ToInstruction($lblSetBubble))

    $normInsts.Add([dnlib.DotNet.Emit.OpCodes]::Ldloc_0.ToInstruction())
    $normInsts.Add([dnlib.DotNet.Emit.OpCodes]::Ldfld.ToInstruction($dataField))
    $normInsts.Add([dnlib.DotNet.Emit.OpCodes]::Ldfld.ToInstruction($addToChatField))
    $normInsts.Add([dnlib.DotNet.Emit.OpCodes]::Brfalse.ToInstruction($lblDone))

    $normInsts.Add($lblSetBubble)
    $normInsts.Add([dnlib.DotNet.Emit.OpCodes]::Ldfld.ToInstruction($dataField))
    $normInsts.Add([dnlib.DotNet.Emit.OpCodes]::Ldc_I4_1.ToInstruction())
    $normInsts.Add([dnlib.DotNet.Emit.OpCodes]::Stfld.ToInstruction($showBubbleField))

    for ($i = 0; $i -lt $normInsts.Count; $i++) {
        $handleChat.Body.Instructions.Insert($step2InsertIdx + $i, $normInsts[$i])
    }
    $handleChat.Body.SimplifyBranches()
    $handleChat.Body.OptimizeBranches()
    $handleChat.Body.OptimizeMacros()
    Write-Host "  HandleChat successfully patched with $($normInsts.Count) instructions."
}

Write-Host "Step 3: Patching ProcessChatMessage to include inactive ChatBot and activate hierarchy..."
$procChat = $bridge.FindMethod("ProcessChatMessage")
$cbType = $mod.Find("LLMUnitySamples.ChatBot", $true)
$objType = $coreMod.Find("UnityEngine.Object", $true)
$findMethod = $null
if ($null -ne $objType) {
    $findMethod = $objType.Methods | Where-Object {
        $_.Name -eq "FindFirstObjectByType" -and
        $_.GenericParameters.Count -eq 1 -and
        $_.Parameters.Count -eq 1 -and
        $_.Parameters[0].Type.TypeName -eq "FindObjectsInactive"
    } | Select-Object -First 1
}
$ffIdx = -1
if ($null -ne $procChat -and $procChat.HasBody) {
    for ($i = 0; $i -lt $procChat.Body.Instructions.Count; $i++) {
        $inst = $procChat.Body.Instructions[$i]
        if ($inst.Operand -ne $null -and $inst.Operand.ToString() -like "*FindFirstObjectByType*") {
            $ffIdx = $i
            break
        }
    }
}
$chatBotLocal = $null
$activeInstIdx = -1
if ($null -ne $procChat -and $procChat.HasBody -and $null -ne $cbType -and $ffIdx -ge 0) {
    $chatBotLocal = $procChat.Body.Variables | Where-Object {
        $_.Type -and $_.Type.TypeName -eq $cbType.Name
    } | Select-Object -First 1
    for ($j = $ffIdx + 1; $j -lt [Math]::Min($ffIdx + 12, $procChat.Body.Instructions.Count); $j++) {
        $op = $procChat.Body.Instructions[$j].OpCode
        if ($op -eq [dnlib.DotNet.Emit.OpCodes]::Brfalse -or $op -eq [dnlib.DotNet.Emit.OpCodes]::Brfalse_S) {
            $activeInstIdx = $j + 2  # after brfalse target block guard
            break
        }
    }
}

if (
    $null -eq $procChat -or -not $procChat.HasBody -or
    $ffIdx -lt 0 -or $null -eq $findMethod -or $null -eq $cbType -or
    $null -eq $chatBotLocal -or $activeInstIdx -lt 0 -or
    $activeInstIdx -ge $procChat.Body.Instructions.Count
) {
    Write-Host "[WARN] [SKIP] Step 3: ProcessChatMessage / FindFirstObjectByType<ChatBot> pattern not found (ffIdx=$ffIdx)."
} else {
    Write-Host "  FindFirstObjectByType found at index $ffIdx"
    $cbSig = New-Object dnlib.DotNet.ClassSig($cbType)
    $spec = New-Object dnlib.DotNet.MethodSpecUser($mod.Import($findMethod), (New-Object dnlib.DotNet.GenericInstMethodSig($cbSig)))

    $compType = $coreMod.Find("UnityEngine.Component", $true)
    $getTrans = $mod.Import($compType.FindMethod("get_transform"))
    $getGo = $mod.Import($compType.FindMethod("get_gameObject"))

    $transType = $coreMod.Find("UnityEngine.Transform", $true)
    $getParent = $mod.Import($transType.FindMethod("get_parent"))

    $goType = $coreMod.Find("UnityEngine.GameObject", $true)
    $getActiveSelf = $mod.Import($goType.FindMethod("get_activeSelf"))
    $setActive = $mod.Import($goType.FindMethod("SetActive"))

    $opIneq = $mod.Import($objType.FindMethod("op_Inequality"))

    $transLocal = New-Object dnlib.DotNet.Emit.Local($mod.Import((New-Object dnlib.DotNet.ClassSig($transType))))
    $procChat.Body.Variables.Add($transLocal)

    # Insert ldc.i4.1 before $ffIdx and change call operand to $spec
    $procChat.Body.Instructions.Insert($ffIdx, [dnlib.DotNet.Emit.OpCodes]::Ldc_I4_1.ToInstruction())
    $procChat.Body.Instructions[$ffIdx + 1].Operand = $spec

    $lblAfterActive = $procChat.Body.Instructions[$activeInstIdx]
    $lblLoop = [dnlib.DotNet.Emit.OpCodes]::Ldloc.ToInstruction($transLocal)
    $lblLoopDone = $lblAfterActive
    $lblNext = [dnlib.DotNet.Emit.OpCodes]::Ldloc.ToInstruction($transLocal)

    $actInsts = New-Object System.Collections.Generic.List[dnlib.DotNet.Emit.Instruction]
    $actInsts.Add([dnlib.DotNet.Emit.OpCodes]::Ldloc.ToInstruction($chatBotLocal))
    $actInsts.Add([dnlib.DotNet.Emit.OpCodes]::Callvirt.ToInstruction($getTrans))
    $actInsts.Add([dnlib.DotNet.Emit.OpCodes]::Stloc.ToInstruction($transLocal))

    $actInsts.Add($lblLoop)
    $actInsts.Add([dnlib.DotNet.Emit.OpCodes]::Ldnull.ToInstruction())
    $actInsts.Add([dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Call, [dnlib.DotNet.IMethod]$opIneq))
    $actInsts.Add([dnlib.DotNet.Emit.OpCodes]::Brfalse.ToInstruction($lblLoopDone))

    $actInsts.Add([dnlib.DotNet.Emit.OpCodes]::Ldloc.ToInstruction($transLocal))
    $actInsts.Add([dnlib.DotNet.Emit.OpCodes]::Callvirt.ToInstruction($getGo))
    $actInsts.Add([dnlib.DotNet.Emit.OpCodes]::Callvirt.ToInstruction($getActiveSelf))
    $actInsts.Add([dnlib.DotNet.Emit.OpCodes]::Brtrue.ToInstruction($lblNext))

    $actInsts.Add([dnlib.DotNet.Emit.OpCodes]::Ldloc.ToInstruction($transLocal))
    $actInsts.Add([dnlib.DotNet.Emit.OpCodes]::Callvirt.ToInstruction($getGo))
    $actInsts.Add([dnlib.DotNet.Emit.OpCodes]::Ldc_I4_1.ToInstruction())
    $actInsts.Add([dnlib.DotNet.Emit.OpCodes]::Callvirt.ToInstruction($setActive))

    $actInsts.Add($lblNext)
    $actInsts.Add([dnlib.DotNet.Emit.OpCodes]::Callvirt.ToInstruction($getParent))
    $actInsts.Add([dnlib.DotNet.Emit.OpCodes]::Stloc.ToInstruction($transLocal))
    $actInsts.Add([dnlib.DotNet.Emit.OpCodes]::Br.ToInstruction($lblLoop))

    for ($i = 0; $i -lt $actInsts.Count; $i++) {
        $procChat.Body.Instructions.Insert($activeInstIdx + $i, $actInsts[$i])
    }

    $procChat.Body.SimplifyBranches()
    $procChat.Body.OptimizeBranches()
    $procChat.Body.OptimizeMacros()
    Write-Host "  ProcessChatMessage hierarchy activation inserted successfully."
}

Write-Host "Step 4: Hardening ChatBot.AllowInput against null inputBubble..."
$allowInput = if ($null -ne $cbType) { $cbType.FindMethod("AllowInput") } else { $null }
$inputBubbleField = if ($null -ne $cbType) { $cbType.Fields | Where-Object { $_.Name -eq "inputBubble" } | Select-Object -First 1 } else { $null }
$blockInputField = if ($null -ne $cbType) { $cbType.Fields | Where-Object { $_.Name -eq "blockInput" } | Select-Object -First 1 } else { $null }
$reActInst = $null
if ($null -ne $allowInput -and $allowInput.HasBody) {
    $reActInst = $allowInput.Body.Instructions | Where-Object {
        $_.Operand -ne $null -and $_.Operand.ToString() -match "ReActivateInputField"
    } | Select-Object -First 1
}

if (
    $null -eq $allowInput -or -not $allowInput.HasBody -or
    $null -eq $inputBubbleField -or $null -eq $blockInputField -or
    $null -eq $reActInst
) {
    Write-Host "[WARN] [SKIP] Step 4: ChatBot.AllowInput / ReActivateInputField pattern not found."
} else {
    $reActMethod = $reActInst.Operand
    $allowInput.Body.Instructions.Clear()
    $lblCallReAct = [dnlib.DotNet.Emit.OpCodes]::Ldarg_0.ToInstruction()
    $allowInput.Body.Instructions.Add([dnlib.DotNet.Emit.OpCodes]::Ldarg_0.ToInstruction())
    $allowInput.Body.Instructions.Add([dnlib.DotNet.Emit.OpCodes]::Ldc_I4_0.ToInstruction())
    $allowInput.Body.Instructions.Add([dnlib.DotNet.Emit.OpCodes]::Stfld.ToInstruction($blockInputField))
    $allowInput.Body.Instructions.Add([dnlib.DotNet.Emit.OpCodes]::Ldarg_0.ToInstruction())
    $allowInput.Body.Instructions.Add([dnlib.DotNet.Emit.OpCodes]::Ldfld.ToInstruction($inputBubbleField))
    $allowInput.Body.Instructions.Add([dnlib.DotNet.Emit.OpCodes]::Brtrue.ToInstruction($lblCallReAct))
    $allowInput.Body.Instructions.Add([dnlib.DotNet.Emit.OpCodes]::Ret.ToInstruction())
    $allowInput.Body.Instructions.Add($lblCallReAct)
    $allowInput.Body.Instructions.Add([dnlib.DotNet.Emit.OpCodes]::Ldfld.ToInstruction($inputBubbleField))
    $allowInput.Body.Instructions.Add([dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Callvirt, [dnlib.DotNet.IMethod]$reActMethod))
    $allowInput.Body.Instructions.Add([dnlib.DotNet.Emit.OpCodes]::Ret.ToInstruction())
    $allowInput.Body.SimplifyBranches()
    $allowInput.Body.OptimizeBranches()
    $allowInput.Body.OptimizeMacros()
    Write-Host "  ChatBot.AllowInput null-check hardened successfully."
}

Write-Host "Step 5: Compiling and injecting helper MonoBehaviours (AlphaSpontaneousToggle + AlphaChatScrollFade)..."
$cscPath = "C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if (-not (Test-Path $cscPath)) { throw "Missing .NET 4 csc.exe at $cscPath" }

function Inject-HelperMonoBehaviour {
    param(
        [string]$CsFileName,
        [string]$TypeName
    )

    $csPath = Join-Path $PSScriptRoot $CsFileName
    if (-not (Test-Path $csPath)) { throw "Missing $csPath" }

    $tmpHelperDll = Join-Path $PSScriptRoot ($TypeName + ".tmp.dll")
    $helperMod = $null
    try {
        $refNames = @(
            "UnityEngine.CoreModule.dll",
            "UnityEngine.UI.dll",
            "UnityEngine.UIModule.dll",
            "UnityEngine.TextRenderingModule.dll",
            "Unity.TextMeshPro.dll",
            "UnityEngine.UnityWebRequestModule.dll"
        )
        $cscArgs = @("/nologo", "/nowarn:1684", "/target:library", "/optimize+", "/out:$tmpHelperDll", "/r:$srcDll")
        foreach ($rn in $refNames) {
            $cand = Join-Path $managedDir $rn
            if (-not (Test-Path $cand)) { throw "Required assembly reference not found: $rn" }
            $cscArgs += "/r:$cand"
        }
        $cscArgs += $csPath

        $cscOut = & $cscPath @cscArgs 2>&1
        if ($LASTEXITCODE -ne 0) {
            throw ("csc.exe compilation failed for ${CsFileName}:`n" + ($cscOut -join "`n"))
        }

        $helperMod = [dnlib.DotNet.ModuleDefMD]::Load($tmpHelperDll)
        $srcType = $helperMod.Find($TypeName, $false)
        if ($null -eq $srcType) { throw "$TypeName type not found in compiled helper DLL." }

        # Remove prior copy if ever run against an already-patched base
        $existingType = $mod.Types | Where-Object { $_.FullName -eq $TypeName } | Select-Object -First 1
        if ($null -ne $existingType) {
            [void]$mod.Types.Remove($existingType)
        }

        $newType = New-Object dnlib.DotNet.TypeDefUser("", $TypeName, ($mod.Import($srcType.BaseType)))
        $newType.Attributes = $srcType.Attributes
        $mod.Types.Add($newType)

        function Resolve-TargetType {
            param([dnlib.DotNet.ITypeDefOrRef]$tref)
            if ($null -eq $tref) { return $null }
            if ($tref -eq $srcType) { return $newType }
            if ($null -ne $tref.Scope -and $tref.Scope.Name -eq "Assembly-CSharp") {
                $localT = $mod.Find($tref.FullName, $true)
                if ($null -ne $localT) { return $localT }
            }
            return $null
        }

        function Clone-TypeSig {
            param([dnlib.DotNet.TypeSig]$sig)
            if ($null -eq $sig) { return $null }
            if ($sig -is [dnlib.DotNet.TypeDefOrRefSig]) {
                $localT = Resolve-TargetType $sig.TypeDefOrRef
                if ($null -ne $localT) {
                    if ($localT.IsValueType) { return (New-Object dnlib.DotNet.ValueTypeSig($localT)) }
                    return (New-Object dnlib.DotNet.ClassSig($localT))
                }
                return (New-Object dnlib.DotNet.Importer($mod)).Import($sig)
            }
            if ($sig -is [dnlib.DotNet.SZArraySig]) {
                return (New-Object dnlib.DotNet.SZArraySig((Clone-TypeSig $sig.Next)))
            }
            if ($sig -is [dnlib.DotNet.ByRefSig]) {
                return (New-Object dnlib.DotNet.ByRefSig((Clone-TypeSig $sig.Next)))
            }
            if ($sig -is [dnlib.DotNet.PtrSig]) {
                return (New-Object dnlib.DotNet.PtrSig((Clone-TypeSig $sig.Next)))
            }
            if ($sig -is [dnlib.DotNet.PinnedSig]) {
                return (New-Object dnlib.DotNet.PinnedSig((Clone-TypeSig $sig.Next)))
            }
            if ($sig -is [dnlib.DotNet.GenericInstSig]) {
                $genClass = Clone-TypeSig $sig.GenericType
                $genArgs = New-Object 'System.Collections.Generic.List[dnlib.DotNet.TypeSig]'
                foreach ($ga in $sig.GenericArguments) {
                    $genArgs.Add((Clone-TypeSig $ga))
                }
                return (New-Object dnlib.DotNet.GenericInstSig([dnlib.DotNet.ClassOrValueTypeSig]$genClass, $genArgs))
            }
            return (New-Object dnlib.DotNet.Importer($mod)).Import($sig)
        }

        function Import-Operand {
            param($op)
            if ($null -eq $op) { return $null }
            if ($op -is [dnlib.DotNet.IField] -and $fieldMap.ContainsKey($op)) {
                return $fieldMap[$op]
            }
            if ($op -is [dnlib.DotNet.IMethod] -and $methodMap.ContainsKey($op)) {
                return $methodMap[$op]
            }
            if ($op -is [dnlib.DotNet.ITypeDefOrRef]) {
                $localT = Resolve-TargetType $op
                if ($null -ne $localT) { return $localT }
            }
            if ($op -is [dnlib.DotNet.MemberRef] -and $null -ne $op.DeclaringType) {
                $localDT = Resolve-TargetType $op.DeclaringType
                if ($null -ne $localDT) {
                    if ($op.IsFieldRef) {
                        $rf = $localDT.Fields | Where-Object { $_.Name -eq $op.Name } | Select-Object -First 1
                        if ($null -ne $rf) { return $rf }
                    } elseif ($op.IsMethodRef) {
                        $rm = $localDT.Methods | Where-Object { $_.Name -eq $op.Name } | Select-Object -First 1
                        if ($null -ne $rm) { return $rm }
                    }
                }
            }
            $imp = New-Object dnlib.DotNet.Importer($mod)
            if ($op -is [dnlib.DotNet.MethodSpec]) {
                $baseM = Import-Operand $op.Method
                $genArgs = New-Object 'System.Collections.Generic.List[dnlib.DotNet.TypeSig]'
                foreach ($ga in $op.GenericInstMethodSig.GenericArguments) {
                    $genArgs.Add((Clone-TypeSig $ga))
                }
                $gimSig = New-Object dnlib.DotNet.GenericInstMethodSig($genArgs)
                return (New-Object dnlib.DotNet.MethodSpecUser([dnlib.DotNet.IMethodDefOrRef]$baseM, $gimSig))
            }
            if ($op -is [dnlib.DotNet.ITypeDefOrRef]) { return $imp.Import($op) }
            if ($op -is [dnlib.DotNet.IField]) { return $imp.Import($op) }
            if ($op -is [dnlib.DotNet.IMethod]) { return $imp.Import($op) }
            return $op
        }

        # Clone fields
        $fieldMap = @{}
        foreach ($f in $srcType.Fields) {
            $fSig = New-Object dnlib.DotNet.FieldSig((Clone-TypeSig $f.FieldSig.Type))
            $nf = New-Object dnlib.DotNet.FieldDefUser($f.Name, $fSig, $f.Attributes)
            if ($f.HasConstant -and $null -ne $f.Constant) {
                $nf.Constant = New-Object dnlib.DotNet.ConstantUser($f.Constant.Value, $f.Constant.Type)
            }
            $newType.Fields.Add($nf)
            $fieldMap[$f] = $nf
        }

        # Pre-create method definitions so intra-class calls resolve across methods
        $methodMap = @{}
        $methodPairs = @()
        foreach ($m in $srcType.Methods) {
            $retSig = Clone-TypeSig $m.MethodSig.RetType
            $paramSigs = New-Object 'System.Collections.Generic.List[dnlib.DotNet.TypeSig]'
            foreach ($ps in $m.MethodSig.Params) {
                $paramSigs.Add((Clone-TypeSig $ps))
            }
            $mSig = New-Object dnlib.DotNet.MethodSig($m.MethodSig.CallingConvention, $m.MethodSig.GenParamCount, $retSig, $paramSigs)
            $nm = New-Object dnlib.DotNet.MethodDefUser($m.Name, $mSig, $m.ImplAttributes, $m.Attributes)
            foreach ($pd in $m.ParamDefs) {
                $nm.ParamDefs.Add((New-Object dnlib.DotNet.ParamDefUser($pd.Name, $pd.Sequence, $pd.Attributes)))
            }
            $newType.Methods.Add($nm)
            $methodMap[$m] = $nm
            $methodPairs += ,@($m, $nm)
        }

        # Clone IL bodies
        foreach ($pair in $methodPairs) {
            $srcM = $pair[0]
            $dstM = $pair[1]
            if (-not $srcM.HasBody) { continue }

            $sb = $srcM.Body
            $db = New-Object dnlib.DotNet.Emit.CilBody
            $db.InitLocals = $sb.InitLocals

            $localMap = @{}
            foreach ($loc in $sb.Variables) {
                $nLoc = New-Object dnlib.DotNet.Emit.Local((Clone-TypeSig $loc.Type), $loc.Name)
                [void]$db.Variables.Add($nLoc)
                $localMap[$loc] = $nLoc
            }

            $paramMap = @{}
            for ($pi = 0; $pi -lt $srcM.Parameters.Count; $pi++) {
                $paramMap[$srcM.Parameters[$pi]] = $dstM.Parameters[$pi]
            }

            $instrMap = @{}
            $rawList = @()
            foreach ($ins in $sb.Instructions) {
                $op = $ins.Operand
                if ($op -is [dnlib.DotNet.Emit.Local]) {
                    $newOp = $localMap[$op]
                } elseif ($op -is [dnlib.DotNet.Parameter]) {
                    $newOp = $paramMap[$op]
                } elseif ($op -is [dnlib.DotNet.Emit.Instruction] -or $op -is [dnlib.DotNet.Emit.Instruction[]]) {
                    $newOp = $null
                } else {
                    $newOp = Import-Operand $op
                }
                $newIns = New-Object dnlib.DotNet.Emit.Instruction($ins.OpCode, $newOp)
                $instrMap[$ins] = $newIns
                $db.Instructions.Add($newIns)
                $rawList += ,@($ins, $newIns)
            }

            # Fix branch targets
            foreach ($ip in $rawList) {
                $oldOp = $ip[0].Operand
                if ($oldOp -is [dnlib.DotNet.Emit.Instruction]) {
                    $ip[1].Operand = $instrMap[$oldOp]
                } elseif ($oldOp -is [dnlib.DotNet.Emit.Instruction[]]) {
                    $targets = @()
                    foreach ($t in $oldOp) { $targets += $instrMap[$t] }
                    $ip[1].Operand = [dnlib.DotNet.Emit.Instruction[]]$targets
                }
            }

            # Clone exception handlers (try / catch / finally)
            foreach ($eh in $sb.ExceptionHandlers) {
                $neh = New-Object dnlib.DotNet.Emit.ExceptionHandler($eh.HandlerType)
                if ($null -ne $eh.TryStart) { $neh.TryStart = $instrMap[$eh.TryStart] }
                if ($null -ne $eh.TryEnd) { $neh.TryEnd = $instrMap[$eh.TryEnd] }
                if ($null -ne $eh.HandlerStart) { $neh.HandlerStart = $instrMap[$eh.HandlerStart] }
                if ($null -ne $eh.HandlerEnd) { $neh.HandlerEnd = $instrMap[$eh.HandlerEnd] }
                if ($null -ne $eh.FilterStart) { $neh.FilterStart = $instrMap[$eh.FilterStart] }
                if ($null -ne $eh.CatchType) { $neh.CatchType = [dnlib.DotNet.ITypeDefOrRef](Import-Operand $eh.CatchType) }
                $db.ExceptionHandlers.Add($neh)
            }

            $db.SimplifyBranches()
            $db.OptimizeBranches()
            $db.OptimizeMacros()
            $dstM.Body = $db
        }

        return $newType
    }
    finally {
        if ($null -ne $helperMod) { $helperMod.Dispose() }
        if (Test-Path $tmpHelperDll) { Remove-Item $tmpHelperDll -Force -ErrorAction SilentlyContinue }
    }
}

# 5A. AlphaSpontaneousToggle -> SettingsHandlerToggles.Start()
$didStep5A = $false
try {
    $newToggleType = Inject-HelperMonoBehaviour -CsFileName "AlphaSpontaneousToggle.cs" -TypeName "AlphaSpontaneousToggle"
    $settingsToggles = $mod.Find("SettingsHandlerToggles", $true)
    $discordField = if ($null -ne $settingsToggles) { $settingsToggles.Fields | Where-Object { $_.Name -eq "enableDiscordRPCToggle" } | Select-Object -First 1 } else { $null }
    $settingsStart = if ($null -ne $settingsToggles) { $settingsToggles.FindMethod("Start") } else { $null }
    $attachToggleMethod = if ($null -ne $newToggleType) { $newToggleType.FindMethod("AttachBelow") } else { $null }
    if ($null -eq $settingsToggles -or $null -eq $discordField -or $null -eq $settingsStart -or -not $settingsStart.HasBody -or $null -eq $attachToggleMethod) {
        Write-Host "[WARN] [SKIP] Step 5A: SettingsHandlerToggles / enableDiscordRPCToggle / Start() not found."
    } else {
        $sBody = $settingsStart.Body
        $sBody.SimplifyMacros($settingsStart.Parameters)
        $sBody.SimplifyBranches()
        $instrs = $sBody.Instructions
        $retIdx = -1
        for ($i = $instrs.Count - 1; $i -ge 0; $i--) {
            if ($instrs[$i].OpCode -eq [dnlib.DotNet.Emit.OpCodes]::Ret) { $retIdx = $i; break }
        }
        if ($retIdx -lt 0) {
            Write-Host "[WARN] [SKIP] Step 5A: Could not find final ret in SettingsHandlerToggles.Start()."
        } else {
            $retIns = $instrs[$retIdx]
            $retIns.OpCode = [dnlib.DotNet.Emit.OpCodes]::Ldarg_0
            $retIns.Operand = $null
            $instrs.Insert($retIdx + 1, [dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Ldfld, $discordField))
            $instrs.Insert($retIdx + 2, [dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Call, [dnlib.DotNet.IMethod]$attachToggleMethod))
            $instrs.Insert($retIdx + 3, [dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Ret))
            $sBody.OptimizeBranches()
            $sBody.OptimizeMacros()
            $didStep5A = $true
            Write-Host "  AlphaSpontaneousToggle injected and hooked into SettingsHandlerToggles.Start()."
        }
    }
} catch {
    Write-Host "[WARN] [SKIP] Step 5A failed: $($_.Exception.Message)"
}

# 5B. AlphaChatScrollFade -> LLMUnitySamples.ChatBot.Start()
$didStep5B = $false
try {
    $newFadeType = Inject-HelperMonoBehaviour -CsFileName "AlphaChatScrollFade.cs" -TypeName "AlphaChatScrollFade"
    $chatBotType = $mod.Find("LLMUnitySamples.ChatBot", $true)
    $chatStart = if ($null -ne $chatBotType) { $chatBotType.FindMethod("Start") } else { $null }
    $attachFadeMethod = if ($null -ne $newFadeType) { $newFadeType.FindMethod("Attach") } else { $null }
    if ($null -eq $chatBotType -or $null -eq $chatStart -or -not $chatStart.HasBody -or $null -eq $attachFadeMethod) {
        Write-Host "[WARN] [SKIP] Step 5B: LLMUnitySamples.ChatBot.Start() or AlphaChatScrollFade.Attach not found."
    } else {
        $cBody = $chatStart.Body
        $cBody.SimplifyMacros($chatStart.Parameters)
        $cBody.SimplifyBranches()
        $cInstrs = $cBody.Instructions
        $cRetIdx = -1
        for ($i = $cInstrs.Count - 1; $i -ge 0; $i--) {
            if ($cInstrs[$i].OpCode -eq [dnlib.DotNet.Emit.OpCodes]::Ret) { $cRetIdx = $i; break }
        }
        if ($cRetIdx -lt 0) {
            Write-Host "[WARN] [SKIP] Step 5B: Could not find final ret in ChatBot.Start()."
        } else {
            $cRetIns = $cInstrs[$cRetIdx]
            $cRetIns.OpCode = [dnlib.DotNet.Emit.OpCodes]::Ldarg_0
            $cRetIns.Operand = $null
            $cInstrs.Insert($cRetIdx + 1, [dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Call, [dnlib.DotNet.IMethod]$attachFadeMethod))
            $cInstrs.Insert($cRetIdx + 2, [dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Ret))
            $cBody.OptimizeBranches()
            $cBody.OptimizeMacros()
            $didStep5B = $true
            Write-Host "  AlphaChatScrollFade injected and hooked into LLMUnitySamples.ChatBot.Start()."
        }
    }
} catch {
    Write-Host "[WARN] [SKIP] Step 5B failed: $($_.Exception.Message)"
}

Write-Host "Step 5C: Exposing /health and /ping endpoints in $bridgeFullName.RouteRequest..."
$didStep5C = $false
$routeReq = $bridge.FindMethod("RouteRequest")
$handleStatus = $bridge.FindMethod("HandleStatus")
$strEqMethod = [string].GetMethod("op_Equality", [type[]]@([string], [string]))
if ($null -eq $routeReq -or -not $routeReq.HasBody -or $null -eq $handleStatus -or $null -eq $strEqMethod) {
    Write-Host "[WARN] [SKIP] Step 5C: $bridgeFullName.RouteRequest / HandleStatus not found."
} else {
    $strEqRef = $mod.Import($strEqMethod)
    $rBody = $routeReq.Body
    $rBody.SimplifyMacros($routeReq.Parameters)
    $rBody.SimplifyBranches()
    $rInstrs = $rBody.Instructions

    $origFirst = $rInstrs[0]
    $lblHealth = [dnlib.DotNet.Emit.OpCodes]::Ldarg_0.ToInstruction()

    $healthInsts = New-Object System.Collections.Generic.List[dnlib.DotNet.Emit.Instruction]
    $healthInsts.Add([dnlib.DotNet.Emit.OpCodes]::Ldarg_1.ToInstruction())
    $healthInsts.Add([dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Ldstr, "/health"))
    $healthInsts.Add([dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Call, [dnlib.DotNet.IMethod]$strEqRef))
    $healthInsts.Add([dnlib.DotNet.Emit.OpCodes]::Brtrue.ToInstruction($lblHealth))

    $healthInsts.Add([dnlib.DotNet.Emit.OpCodes]::Ldarg_1.ToInstruction())
    $healthInsts.Add([dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Ldstr, "/ping"))
    $healthInsts.Add([dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Call, [dnlib.DotNet.IMethod]$strEqRef))
    $healthInsts.Add([dnlib.DotNet.Emit.OpCodes]::Brfalse.ToInstruction($origFirst))

    $healthInsts.Add($lblHealth)
    $healthInsts.Add([dnlib.DotNet.Emit.Instruction]::Create([dnlib.DotNet.Emit.OpCodes]::Call, [dnlib.DotNet.IMethod]$handleStatus))
    $healthInsts.Add([dnlib.DotNet.Emit.OpCodes]::Ret.ToInstruction())

    for ($i = 0; $i -lt $healthInsts.Count; $i++) {
        $rInstrs.Insert($i, $healthInsts[$i])
    }
    $rBody.OptimizeBranches()
    $rBody.OptimizeMacros()
    $didStep5C = $true
    Write-Host "  /health and /ping routes injected into $bridgeFullName.RouteRequest."
}

Write-Host "Step 5D: Routing MateEngine direct chat clients from :8000 to AlphaVision Bridge (:5001)..."
$rewrittenProxies = @()
foreach ($proxyTypeName in @("LLMUnitySamples.ChatBot", "SillyTavernLLMProxy", "SillyTavernChatAdapter")) {
    $pt = $mod.Find($proxyTypeName, $true)
    if ($null -eq $pt) {
        Write-Host "[WARN] [SKIP] Step 5D: $proxyTypeName not found in Assembly-CSharp.dll."
        continue
    }
    $ctor = $pt.FindMethod(".ctor")
    if ($null -eq $ctor -or -not $ctor.HasBody) {
        Write-Host "[WARN] [SKIP] Step 5D: $proxyTypeName..ctor not found."
        continue
    }
    $rewritten = 0
    foreach ($ins in $ctor.Body.Instructions) {
        if ($ins.OpCode -eq [dnlib.DotNet.Emit.OpCodes]::Ldstr -and $ins.Operand -eq "http://127.0.0.1:8000") {
            $ins.Operand = "http://127.0.0.1:5001"
            $rewritten++
        }
    }
    if ($rewritten -eq 0) {
        Write-Host "[WARN] [SKIP] Step 5D: http://127.0.0.1:8000 literal not found in $proxyTypeName..ctor."
    } else {
        $rewrittenProxies += $proxyTypeName
        Write-Host "  Rewrote $proxyTypeName..ctor URL to http://127.0.0.1:5001 ($rewritten literal)."
    }
}

Write-Host "Step 6: Writing modified Assembly-CSharp.dll..."
$mod.Write($targetDll)
$mod.Dispose()
$coreMod.Dispose()

Write-Host "Step 7: Verifying written Assembly-CSharp.dll loads cleanly via dnlib..."
$verifyMod = [dnlib.DotNet.ModuleDefMD]::Load($targetDll)
try {
    if ($didStep5A) {
        $vt = $verifyMod.Find("AlphaSpontaneousToggle", $true)
        if ($null -eq $vt) { throw "Verification failed: AlphaSpontaneousToggle missing from written DLL." }
        $vs = $verifyMod.Find("SettingsHandlerToggles", $true).FindMethod("Start")
        $hasToggleCall = $vs.Body.Instructions | Where-Object { $_.OpCode -eq [dnlib.DotNet.Emit.OpCodes]::Call -and $_.Operand.ToString() -match "AlphaSpontaneousToggle::AttachBelow" } | Select-Object -First 1
        if (-not $hasToggleCall) { throw "Verification failed: AttachBelow call missing from SettingsHandlerToggles.Start()." }
    }
    if ($didStep5B) {
        $vf = $verifyMod.Find("AlphaChatScrollFade", $true)
        if ($null -eq $vf) { throw "Verification failed: AlphaChatScrollFade missing from written DLL." }
        $vc = $verifyMod.Find("LLMUnitySamples.ChatBot", $true).FindMethod("Start")
        $hasFadeCall = $vc.Body.Instructions | Where-Object { $_.OpCode -eq [dnlib.DotNet.Emit.OpCodes]::Call -and $_.Operand.ToString() -match "AlphaChatScrollFade::Attach" } | Select-Object -First 1
        if (-not $hasFadeCall) { throw "Verification failed: Attach call missing from LLMUnitySamples.ChatBot.Start()." }
    }
    if ($didStep5C) {
        $vr = $verifyMod.Find($bridgeFullName, $true).FindMethod("RouteRequest")
        $hasHealth = $vr.Body.Instructions | Where-Object { $_.OpCode -eq [dnlib.DotNet.Emit.OpCodes]::Ldstr -and $_.Operand -eq "/health" } | Select-Object -First 1
        $hasPing = $vr.Body.Instructions | Where-Object { $_.OpCode -eq [dnlib.DotNet.Emit.OpCodes]::Ldstr -and $_.Operand -eq "/ping" } | Select-Object -First 1
        if (-not $hasHealth -or -not $hasPing) { throw "Verification failed: /health or /ping missing from $bridgeFullName.RouteRequest()." }
    }
    foreach ($proxyTypeName in $rewrittenProxies) {
        $vCtor = $verifyMod.Find($proxyTypeName, $true).FindMethod(".ctor")
        $hasBridgeUrl = $vCtor.Body.Instructions | Where-Object { $_.OpCode -eq [dnlib.DotNet.Emit.OpCodes]::Ldstr -and $_.Operand -eq "http://127.0.0.1:5001" } | Select-Object -First 1
        $hasOldUrl = $vCtor.Body.Instructions | Where-Object { $_.OpCode -eq [dnlib.DotNet.Emit.OpCodes]::Ldstr -and $_.Operand -eq "http://127.0.0.1:8000" } | Select-Object -First 1
        if (-not $hasBridgeUrl -or $hasOldUrl) {
            throw "Verification failed: $proxyTypeName..ctor still points to :8000 or is missing :5001."
        }
    }

    $badRefs = $verifyMod.GetAssemblyRefs() | Where-Object { $_.Name -match "tmp|Assembly-CSharp" }
    if ($badRefs) { throw ("Verification failed: stray assembly ref(s): " + ($badRefs.Name -join ", ")) }

    Write-Host ("  Verified OK (5A={0}, 5B={1}, 5C={2}, 5D={3} client(s))." -f $didStep5A, $didStep5B, $didStep5C, $rewrittenProxies.Count)
}
finally {
    $verifyMod.Dispose()
}

Write-Host "SUCCESS: Assembly-CSharp.dll cleanly patched and hardened!"
