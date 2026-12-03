$TaskName = "Octaviq-TradingBot"
if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
    Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Host "Scheduled Task '$TaskName' berhasil dihapus." -ForegroundColor Yellow
} else {
    Write-Host "Scheduled Task '$TaskName' tidak ditemukan." -ForegroundColor Gray
}
