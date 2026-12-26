# A demand-start task separates the authorized long study from the command job.
# No recurring trigger, elevated principal, password, or visible window is used.
param([switch]$Services, [switch]$AttentionRecovery)

$ErrorActionPreference = 'Stop'
if ($Services -and $AttentionRecovery) {
    throw 'Select only one project task type.'
}
$projectRoot = [IO.Path]::GetFullPath((Split-Path -Parent $PSScriptRoot))
$pythonPath = Join-Path $projectRoot '.venv\Scripts\python.exe'
$supervisorPath = Join-Path $projectRoot 'scripts\continue_engineering.py'
$taskName = 'Mingjian-Study-96ee8133-OneShot'
$arguments = '-u "' + $supervisorPath + '" run --task-name ' + $taskName
if ($Services) {
    $supervisorPath = Join-Path $projectRoot 'scripts\keep_services.py'
    $taskName = 'Mingjian-Services-OneShot'
    $arguments = '-u "' + $supervisorPath + '"'
}
if ($AttentionRecovery) {
    $supervisorPath = Join-Path $projectRoot 'scripts\recover_attention_runtime.py'
    $taskName = 'Mingjian-Attention-Recovery-OneShot'
    $arguments = '-u "' + $supervisorPath + '" --watch'
}
$scheduler = New-Object -ComObject 'Schedule.Service'
$scheduler.Connect()
$taskFolder = $scheduler.GetFolder('\')
$existing = @($taskFolder.GetTasks(1)) | Where-Object { $_.Name -eq $taskName }
if ($existing) {
    throw "Task $taskName already exists. Inspect its actual state before resuming."
}
$definition = $scheduler.NewTask(0)
$definition.RegistrationInfo.Description = "One-shot frozen course project study in $projectRoot. No recurring trigger."
$definition.Principal.UserId = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$definition.Principal.LogonType = 3
$definition.Principal.RunLevel = 0
$definition.Settings.Enabled = $true
$definition.Settings.Hidden = $true
$definition.Settings.AllowDemandStart = $true
$definition.Settings.StartWhenAvailable = $true
$definition.Settings.DisallowStartIfOnBatteries = $false
$definition.Settings.StopIfGoingOnBatteries = $false
$definition.Settings.ExecutionTimeLimit = 'PT0S'
$definition.Settings.MultipleInstances = 2
$action = $definition.Actions.Create(0)
$action.Path = $pythonPath
$action.Arguments = $arguments
$action.WorkingDirectory = $projectRoot
$registered = $taskFolder.RegisterTaskDefinition($taskName, $definition, 2, $null, $null, 3, $null)
$running = $registered.Run($null)
@{
    task_name = $registered.Name
    task_state = $registered.State
    instance_guid = $running.InstanceGuid
    engine_pid = $running.EnginePID
    recurring_triggers = $registered.Definition.Triggers.Count
    project = $projectRoot
} | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $projectRoot ('.runtime\' + $taskName + '.json')) -Encoding UTF8
Write-Output "Started one-shot task $taskName with no recurring trigger. Verify supervisor state and case progress separately."
