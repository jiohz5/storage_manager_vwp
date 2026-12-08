"""English UI strings.

Keys must match `ko.py` (`test_i18n` compares them). 한국어가 기본이고,
영어에 빠진 키는 한국어로 되돌아간다 (`i18n.t`).
"""

STRINGS = {
    # -- Tiers -------------------------------------------------
    "tier.normal": "Normal",
    "tier.warn": "Warning",
    "tier.alert": "Alert",
    "tier.emergency": "Emergency",
    "tier.full": "Full",
    "tier.unknown": "Unknown",
    # -- Common ------------------------------------------------
    "common.none": "-",
    "common.save": "Save",
    "common.cancel": "Cancel",
    "common.close": "Close",
    "common.back": "Back",
    "shell.back_to": "Back to {page} (Esc)",
    # -- Account detail dialog ------------------------------------
    "detail.title": "{account} - account detail",
    "detail.loading": "Reading...",
    "detail.failed": "Could not read: {error}",
    "detail.gone": "That account was not found (it may have been removed).",
    "detail.partial_failure": "Could not read: {parts}. The rest is unaffected.",
    "detail.part.sample": "current usage",
    "detail.part.trend": "trend",
    "detail.part.forecast": "FULL forecast",
    "detail.part.scan": "detail scan results",
    "detail.part.health": "backup check",
    "detail.backup_link": "backup: {account}",
    "detail.now_heading": "Now",
    "detail.capacity": "Used / total",
    "detail.free": "Free",
    "detail.inode": "inode usage",
    "detail.quota": "quota",
    "detail.collected": "Last collected",
    "detail.error": "Collection error: {message}",
    "detail.no_sample": "No sample yet (one collection run fills this in).",
    "detail.forecast_heading": "FULL forecast",
    "detail.scan_heading": "Nightly detail scan",
    "detail.scan_delta": "{delta} vs the previous scan",
    "detail.scan_never": "No completed detail scan yet.",
    "detail.health_heading": "Task backups",
    "detail.health_line": "{done} confirmed · {risky} not confirmed",
    "detail.health_none": "No run directories to check.",
    "detail.health_no_link": "No linked backup account, so nothing was judged.",
    "detail.reclaimable": "{size} would be freed (confirmed backups only)",
    "detail.tab.large": "Large files",
    "detail.tab.growth": "Size changes",
    "detail.tab.health": "Backups by task",
    "detail.health.col.task": "Task / run",
    "detail.health.col.status": "Backup",
    "detail.health.col.size": "Size",
    "detail.health.col.reclaim": "Reclaimable",
    "detail.no_rows": "Nothing to show yet (one detail scan fills this in).",
    "detail.btn.trend": "Trend",
    "detail.btn.scan": "Open in detail scan",
    "detail.health_unseen": "{count} with BACKUP unknown (visible from the next nightly scan)",
    "health.tip.backed_up": "Found under the same name at a similar size in the backup account. A cleanup candidate (a person checks before deleting).",
    "health.tip.missing": "BACKUP exists but nothing with the same name was found in the backup account. If lost now, there is nothing to restore from.",
    "health.tip.partial": "Only part of it is in the backup account, or it is too small.",
    "health.tip.unseen": "The inside of the run folder is not in the scan record, so whether BACKUP exists is unknown (older scan or du engine).",
    "health.tip.no_backup_dir": "There is no BACKUP in the run folder yet. Normal for a task in progress.",
    "health.tip.no_link": "No linked backup account, so nothing was judged.",
    "health.tip.found": "Found at: {path}",
    "health.tip.coverage": "Covered {pct}% (backup side {mirror} / BACKUP here {mine})",
    "health.tip.missing_items": "Not in the backup account: {items}",
    "health.tip.coarse": "Matched by run folder name and size only, without the items inside BACKUP.",
    "health.status.backed_up": "confirmed",
    "health.status.missing": "not backed up",
    "health.status.partial": "partial",
    "health.status.no_backup_dir": "before BACKUP",
    "health.status.unseen": "not recorded",
    "health.status.no_link": "no link",
    "scan.tab.summary": "Summary",
    "scan.tab.accounts": "By account",
    "scan.tab.growth": "Size changes",
    "scan.tab.dirs": "Big folders",
    "dirs.col.path": "Folder",
    "dirs.col.size": "Files directly in it",
    "dirs.col.files": "Files",
    "dirs.col.avg": "Average size",
    "dirs.heading": "{account}: {count} folders holding the most files directly",
    "dirs.none": "{account}: no folder with over 1GB of files directly in it yet (filled after the next detail scan).",
    "dirs.new": "Not in the list before",
    "dirs.band.title": "{count} big folders take",
    "dirs.chip.many": "Folders with 10k+ files {count}",
    "dirs.chip.grew": "Folders that grew sharply {count}",
    "dirs.tip": (
        "Sum of the files directly in each folder (subfolders excluded) - finds places where\n"
        "many small files pile up. Folders over 1GB at any depth, biggest first. Use\n"
        "'Explore folders' for totals with subfolders. Double-click opens a terminal there."
    ),
    "scan.tab.large": "Large files",
    "scan.tab.runs": "By run folder",
    "runs.col.account": "Account",
    "runs.col.run": "Task / run",
    "runs.col.size": "Total under run",
    "runs.col.touched": "Last touched",
    "runs.col.cold": "Old share",
    "runs.all_accounts": "All accounts",
    "runs.all_accounts_tip": "Runs of every account in one table (an account column appears; slow with many accounts). Off: the chosen account only.",
    "runs.pick": "Which account's runs?",
    "runs.pick_hint": "One account at a time - pick one to see its run folders (the selector above works too)",
    "runs.pick_placeholder": "Pick an account …",
    "runs.pick_item": "{account}  ·  {count} runs  ·  {size}",
    "runs.pick_item_none": "{account}  ·  no runs",
    "runs.all_name": "All accounts",
    "runs.heading": "{account}: {count} run folders",
    "runs.heading_cut": "showing the {shown} largest and most changed",
    "runs.none": (
        "{account}: no run folders (names with _run_) known yet - they appear after a detail "
        "scan finishes (right after an update, run smvwp_cli.py prepare once)."
    ),
    "runs.band.title": "{count} run folders hold",
    "runs.band.share": "{pct}% of the measured size",
    "runs.band.change": "{delta} since the last scan",
    "runs.chip.new": "Newly created run folders {count}",
    "runs.chip.new_tip": "Runs that were not there when the last scan looked at that place.",
    "runs.chip.grew": "Run folders that grew sharply {count}",
    "runs.chip.grew_tip": "Runs over 1.5 times their size at the last scan.",
    "runs.chip.gone": "Deleted run folders {count}",
    "runs.chip.gone_tip": (
        "Runs the last scan had that were gone when this scan looked at that place - check "
        "here whether a clean-up you asked for happened."
    ),
    "runs.chip.outside": "Runs outside the total {count}",
    "runs.chip.outside_tip": "Runs under a folder that could not be measured to the end (error), so they are not in the account total - left out of the list and the sum. The next pass measures that folder again.",
    "runs.chip.stale": "Runs gone on re-measure {count}",
    "runs.chip.stale_tip": "Run lines left while a big folder was measured in pieces, but missing when the folder below was measured again (deleted or renamed) - left out of the list and the sum.",
    "runs.chip.idle": "Run folders untouched 6+ months {count}",
    "runs.chip.idle_tip": (
        "Even the newest file under the run is over 180 days old - likely a finished run. "
        "It does not mean it can be deleted (it may be a backup or an archive)."
    ),
    "runs.new": "Newly created",
    "runs.new_tip": "Not there when the last scan looked at that place.",
    "runs.gone": "Deleted",
    "runs.gone_tip": "It was {size} at the last scan and is gone now.",
    "runs.was": "{size} at the last scan",
    "runs.unknown_tip": (
        "Not in the last scan, but that scan could not look inside that place (permissions, "
        "time-outs) - whether it is new is unknown."
    ),
    "runs.cold_tip": "{size} under it unchanged for over {days} days (setting detail_scan_cold_days)",
    "runs.tip": (
        "Each task run folder (name with _run_) with the total of everything under it - at\n"
        "any depth; runs inside runs are not counted twice. The unit for asking an account to\n"
        "clean up. Click a header to sort by change since the last scan. 'Ask owners' groups\n"
        "the list per owner. Double-click opens a terminal there. This tool never deletes."
    ),
    "scan.tab.owners": "By owner",
    "owners.col.name": "Owner",
    "owners.col.size": "Size",
    "owners.col.delta": "Since last scan",
    "owners.col.files": "Files",
    "owners.none": "{account}: no usage by owner yet (filled after one pass with the Python walk engine).",
    "owners.caption": "{account}: by file owner - counted while the scan measured sizes",
    "owners.band.title": "Biggest owner",
    "owners.band.sub": "{size} · {pct}% of the account",
    "owners.chip.count": "{count} owners",
    "people.caption": "All {count} accounts by person - pick a row to see that person's cleanup targets",
    "people.tip": (
        "Per-owner totals counted by the scan, added up by name across accounts. Cleanup targets "
        "are the large folders (files directly inside) and large files of each account that belong "
        "to that person - a folder and a file in it can overlap, so they are not added together. "
        "'Old' means unchanged for over {days} days. This tool never deletes anything."
    ),
    "people.none": "No per-person usage yet (filled after one pass with the Python walk engine).",
    "people.band.title": "Biggest user · all accounts",
    "people.band.sub": "{size} · {pct}% of all accounts",
    "people.chip.old": "Untouched {size}",
    "people.chip.pending": "Checking owners {count}",
    "people.chip.pending_tip": "Looking up owners of large folders and files - filled in as they arrive.",
    "people.col.total": "All accounts",
    "people.col.accounts": "By account",
    "people.col.old": "Untouched",
    "people.col.kind": "Kind",
    "people.col.path": "Path",
    "people.col.account": "Account",
    "people.col.size": "Size",
    "people.kind.dir": "Folder",
    "people.kind.file": "File",
    "people.kind.dir_tip": "Large folder - sum of files directly inside (subfolders excluded)",
    "people.kind.file_tip": "A single large file",
    "people.spots.caption": "{name}: {count} cleanup targets - double-click opens a terminal there",
    "people.spots.none": "{name}: nothing in the large folder / large file lists",
    "people.btn.one": "Report for this person",
    "people.btn.one_tip": "Total, per-account share and top cleanup targets ({count} folders and {count} files) of the selected person as text. Copy or save it.",
    "people.btn.all": "Report for everyone",
    "people.btn.all_tip": "Everyone's totals, per-account shares and top cleanup targets ({count} folders and {count} files each) in one text.",
    "people.age.today": "today",
    "people.age.days": "{days} days ago",
    "people.age.months": "{months} months ago",
    "people.age.years": "{years} years ago",
    "people.old": "old",
    "people.old_tip": "Unchanged for over {days} days - look at these first",
    "people.report.title": "Cleanup targets by person (all accounts)",
    "people.report.head": "{people} people · top large folders and files each · old = unchanged for over {days} days",
    "people.report.pending": "({count} items whose owner is not known yet are left out)",
    "people.report.person": "■ {name}  all accounts {total}",
    "people.report.delta": "  ({delta} since the last scan)",
    "people.report.accounts": "By account:",
    "people.report.old_sum": "Untouched {size} (over {days} days)",
    "people.report.dirs": "Top {count} large folders (files directly inside)",
    "people.report.files": "Top {count} large files",
    "people.report.no_spots": "Nothing in the large folder / large file lists",
    "guide.owners": "Biggest owners of this account: {names}",
    "trend.title": "Capacity trend",
    "trend.btn.open": "Trend",
    "trend.col": "Trend",
    "trend.range_label": "Range",
    "trend.range_days": "last {days} days",
    "trend.loading": "Loading...",
    "trend.failed": "Could not load: {error}",
    "trend.no_account": "Pick an account to see its trend.",
    "trend.no_data": "no history",
    "trend.no_data_in_range": "No samples in this range. They build up once the collector runs.",
    "trend.summary": "now {now}% - low {low}% / high {high}% over this range",
    "trend.range": "low {low}% / high {high}%",
    "trend.change": "{delta}%p over the range",
    "trend.gaps": "{count} buckets with no samples (where the line breaks)",
    "trend.note": (
        "The vertical axis is fixed at 0-100%. Stretching it to the data would make "
        "78% to 80% fill the screen and look like a crisis. The dashed lines are "
        "warning (90%) and alert (95%).\n"
        "A break in the line means the collector was not running then - joining it "
        "up would show values we do not have."
    ),
    # -- What to do first: guide shown on click -------------------
    "priority.hint": "Click a line to see the situation and what to do",
    "guide.title": "{account} - what to do",
    "guide.title_general": "What to do",
    "guide.level.critical": "Act now",
    "guide.level.high": "Today",
    "guide.level.medium": "Good to know",
    "guide.section.situation": "Situation",
    "guide.section.why": "Why it comes first",
    "guide.section.steps": "What to do",
    "guide.section.commands": "Check commands - read-only",
    "guide.loading": "Reading the evidence...",
    "guide.bar.now": "Now {pct}%",
    "guide.bar.after": "After cleanup {after}%",
    "guide.bar.now_after": "Now {pct}% - {after}% after the cleanup above",
    "guide.no_evidence": "No evidence yet (one nightly detail scan fills this in).",
    "guide.never_deletes": "This tool never deletes files. Ask the task owner to clean up.",
    "guide.btn.copy_commands": "Copy commands",
    "guide.btn.copy_path": "Copy path",
    "guide.btn.account": "Account detail",
    "guide.btn.scan": "Go to detail scan",
    "guide.copied": "Copied: {text}",
    "guide.partial": "Could not read {parts}; some evidence is missing.",
    "guide.more": " and {count} more",
    "guide.coarse_warning": (
        "Some of these were matched by run folder name and size only, without seeing "
        "inside BACKUP. Open the backup side once before asking for a cleanup."
    ),
    "guide.col.task": "Task / run",
    "guide.col.reclaim": "Frees",
    "guide.col.backup_size": "Backup size",
    "guide.col.backup_at": "Backup location",
    "guide.col.path": "Path",
    "guide.col.size": "Size",
    "guide.col.delta": "vs previous scan",
    "guide.col.status": "Backup",
    "guide.col.missing": "Missing from backup",
    "guide.col.file": "File",
    "guide.col.share": "Share",
    "guide.evidence.cleanup": "Cleanup candidates - found in the backup account with the same names and sizes",
    "guide.evidence.where": "What takes the space - paths that grew most",
    "guide.evidence.no_backup": "Tasks without a confirmed backup",
    "guide.evidence.big_file": "Large files in this account (orange is the one on this line)",
    "guide.evidence.surge": "Where it grew - paths that grew most",
    "guide.full.situation": "The storage holding {account} is {pct}% full.",
    "guide.full.numbers": "Used {used} · free {free}",
    "guide.full.forecast": "At the current rate, FULL in: {forecast}",
    "guide.full.why_now": (
        "At 100% every write to this storage fails. Layouts being saved and running "
        "simulations break halfway, and other accounts on the same storage are "
        "blocked too. That is why it is at the top."
    ),
    "guide.full.why_soon": (
        "Not urgent yet, but in the warning range. Freeing space while there is time "
        "avoids rushed mistakes later."
    ),
    "guide.full.fix.step1": (
        "The {count} candidates below ({freeable} in total) are confirmed in the backup "
        "account with the same names and sizes. Ask the task owners, biggest first."
    ),
    "guide.full.fix.step2": "Before asking, compare the original and backup sizes with the check commands.",
    "guide.full.fix.step3": "After the cleanup, press Refresh on the home screen to see the new usage.",
    "guide.full.nofix.step1": (
        "Look at the paths that grew most below and ask their owners what can go. "
        "Account detail has the large files and size changes."
    ),
    "guide.full.nofix.step2": (
        "The usual reason for no candidates is a missing backup link. Link a backup "
        "account in Account settings and the next scan will find candidates."
    ),
    "guide.full.nofix.step3": "If nothing can be freed now, ask the storage admin for more space or a quota change.",
    "guide.no_backup.situation": (
        "{count} tasks in {account} that reached the BACKUP stage ({size}) were not found "
        "in the linked backup account ({backup})."
    ),
    "guide.no_backup.why": (
        "These tasks exist in one copy only. If they are deleted by mistake or the storage "
        "fails, there is nothing to restore from. It is a loss risk, not a space problem."
    ),
    "guide.no_backup.step1": "'Missing from backup' lists folder names not found in the backup account. Check with whoever runs the backup.",
    "guide.no_backup.step2": "'partial' means the backup is under 95% of the original - the copy may have been cut off.",
    "guide.no_backup.step3": "Keep these tasks out of any cleanup until the backup is confirmed.",
    "guide.no_backup.step4": "Once backed up, this line disappears after the next nightly scan.",
    "guide.cleanup.situation": "{account} has {count} tasks with a confirmed backup. Cleaning them up frees {freeable}.",
    "guide.cleanup.why": (
        "The storage is not urgent, but backed-up tasks still hold their original space. "
        "Cleaning up early avoids rushing later."
    ),
    "guide.cleanup.step1": "These tasks have their BACKUP folders in the backup account with the same names and 95%+ of the size.",
    "guide.cleanup.step2": "Ask the task owners whether the originals can be removed.",
    "guide.cleanup.step3": "Before asking, compare the original and backup sizes with the check commands.",
    "guide.big_file.situation": "One file, {name}, is {size} - {pct}% of the whole account.",
    "guide.big_file.grew": "It grew {delta} since the previous scan.",
    "guide.big_file.new": "It was not on the previous scan's large-file list.",
    "guide.big_file.why": (
        "A single file this big is usually an accident - unfinished simulation output, a "
        "leftover core dump or log. Cleaning up one file makes a big difference."
    ),
    "guide.big_file.step1": "Use the check commands to see the owner and last modified time.",
    "guide.big_file.step2": "If it was modified just now, a running job may still be growing it - tell the owner.",
    "guide.big_file.step3": "If it is not needed, ask the owner to clean it up.",
    "guide.surge.situation": "{account} grew {delta} since the previous scan (now {total}).",
    "guide.surge.why": "Growth this fast overnight usually comes from one job. If it continues, FULL comes that much sooner.",
    "guide.surge.step1": "See below where it grew.",
    "guide.surge.step2": "If it is planned (a new task, a big simulation batch), that is fine.",
    "guide.surge.step3": "If not, ask the owner of that path what is piling up.",
    "guide.unscanned.situation": "Accounts with no finished detail scan: {names}",
    "guide.unscanned.why": (
        "Cleanup candidates, large files and surges only come from the nightly detail scan. "
        "An empty list for these accounts means 'unknown', not 'fine'."
    ),
    "guide.unscanned.step1": "Check the cron status on the Detail scan tab (red means it does not run at night).",
    "guide.unscanned.step2": "Large accounts may need more than one night - see progress on the By account tab.",
    "guide.unscanned.step3": "If urgent, use Run detail scan now.",
    "guide.coarse.situation": "{count} tasks were judged without seeing inside the BACKUP folder.",
    "guide.coarse.why": (
        "This scan record has no folder names inside BACKUP (an older scan, or the du engine). "
        "They were matched by run folder name and total size only, so 'confirmed' may read stronger than it is."
    ),
    "guide.coarse.step1": "With the walker engine (default), folders inside BACKUP are matched one by one from the next nightly scan.",
    "guide.coarse.step2": "With the du engine, raise the scan depth to the run folder depth + 2 (usually 5).",
    "guide.coarse.step3": "Until then, open the backup side yourself before asking for a cleanup.",
    "priority.heading": "What to do first",
    "priority.summary": "{count} things - {critical} need action now - {freeable} could be freed",
    "priority.nothing": "Nothing needs attention first right now.",
    "priority.all_clear": "Nothing to do",
    "priority.unavailable": "Could not work out the priorities. The table below still works.",
    "priority.unscanned": "{count} accounts have no finished detail scan yet and were left out ({names})",
    "priority.coarse": "{count} tasks were judged without seeing inside BACKUP (precise from the next nightly scan)",
    "priority.item.full_shared_with_fix": (
        "{mount} · {accounts} accounts {pct}% - cleaning up frees {freeable} ({count} tasks with a confirmed backup)"
    ),
    "priority.item.full_shared": (
        "{mount} · {accounts} accounts {pct}% - nothing found yet that could be freed"
    ),
    "guide.col.account": "Account",
    "guide.col.tasks": "Cleanup candidates",
    "guide.evidence.shared": "Accounts on this storage - most to clean up first",
    "guide.full.shared": (
        "{count} accounts share {mount}, now {pct}% full: {names}"
    ),
    "guide.full.shared_how": (
        "`df` returns the same filesystem and size for these accounts, so they are treated as one place."
    ),
    "guide.full.why_shared": (
        "Cleaning up one account gives the others on the same storage room too."
    ),
    "guide.full.shared.step": (
        "Start with the account that has the most to clean up. Account detail opens its task list."
    ),
    "priority.item.full_with_fix": "{account} {pct}% - cleaning up frees {freeable} ({count} tasks with a confirmed backup)",
    "priority.item.full": "{account} {pct}% - nothing found yet that could be freed",
    "priority.item.no_backup": "{account}: {count} tasks with no confirmed backup ({size}) - nothing to restore from if they go",
    "priority.item.cleanup": "{account}: cleaning up frees {freeable} ({count} tasks with a confirmed backup)",
    "priority.item.big_file": "{account}: {name} alone is {size}, {pct}% of the account",
    "priority.item.surge": "{account}: grew {delta} since the last scan (now {total})",
    "priority.chip.cold": "Old folder",
    "priority.detail.cold": "{name} - unchanged for over {days} days",
    "priority.item.cold": "{account}: {size} in {name} has not changed for over {days} days",
    "guide.cold.situation": "{size} inside {name} has not changed for over {days} days (90% or more of the folder).",
    "guide.cold.why": "A big chunk that has not changed in a long time is the first place to ask about when cleaning up. Some of it must stay even when old (tape-out archives, for example) - this tool does not judge that it can go.",
    "guide.cold.step1": "Use the commands to see what is inside and whether anything changed recently.",
    "guide.cold.step2": "Check in Account details > backup per task whether the backup account holds the same.",
    "guide.cold.step3": "If it is not meant to be kept, ask the owner of the folder to clean it up.",
    "tree.tab.list": "List",
    "tree.tab.map": "Map",
    "treemap.btn.up": "Up",
    "treemap.btn.home": "Top",
    "treemap.rest": "files here",
    "treemap.share": "{pct}% of the account",
    "treemap.empty": "Nothing to draw.",
    "treemap.hint": (
        "Area is size. Double-click a tile to go inside it. Grey tiles are "
        "computed, not real folders, so they cannot be opened. A red border "
        "marks something worth a look."
    ),
    "digest.run": "Last scan",
    "digest.run_took": "Took {duration}",
    "digest.running": "running",
    "digest.running_detail": "results appear here when it finishes",
    "digest.never_run": "none has finished yet",
    "digest.status.completed": "ran to the end",
    "digest.status.paused": "stopped at morning",
    "digest.status.stopped": "stopped on request",
    "digest.status.error": "stopped on error",
    "digest.status.running": "running",
    "digest.duration_hm": "{hours}h {minutes}m",
    "digest.duration_m": "{minutes}m",
    "digest.delta": "Total growth",
    "digest.delta_detail": "{count} accounts compared with the last scan",
    "digest.no_compare": "no previous scan to compare",
    "digest.biggest": "Grew the most",
    "digest.biggest_detail": "{delta} - now {total}",
    "digest.findings": "Worth a look",
    "digest.findings_none": "nothing stands out right now",
    "digest.findings_detail": "{urgent} of them need attention",
    "digest.findings_heading": "Worth a look",
    "digest.findings_empty": "Nothing stands out. The other tabs have the detail.",
    "digest.findings_hint": "Click a line to open that account's tab.",
    "digest.item.failed": "{account}: {count} paths could not be measured - check permissions or errors",
    "digest.item.partial": "{account}: {count} paths were read only partly - the real size is larger",
    "digest.item.unavailable_unreadable": "{account}: the account path could not be opened in the {when} scan, so it was skipped ({detail}) - check the mount, path and permissions. Showing the previous results",
    "digest.item.unavailable_empty": "{account}: the account path looked empty in the {when} scan, so it was skipped - a mount may be missing. Showing the previous results",
    "digest.item.large_file": "{account}: {name} is {size} ({change})",
    "digest.item.growth": "{account}: grew {delta} since the last scan (now {total})",
    "digest.item.cold": "{account}: {size} in {name} has not changed for over {days} days (last change {newest})",
    "digest.chip.failed": "Failed",
    "digest.chip.unavailable": "Skipped",
    "digest.chip.partial": "Partial",
    "digest.chip.growth": "Growth",
    "digest.chip.large_file": "Large file",
    "digest.chip.cold": "Untouched",
    "digest.chip.grown": "{count} up",
    "digest.chip.shrunk": "{count} down",
    "digest.metric.places": "{count} paths",
    "digest.growth_heading": "By account, since the last scan",
    "digest.growth_hint": "Click to open that account's changes.",
    "digest.growth_tip": "{name}: {delta} (now {total})",
    "load.title": "Server load history",
    "load.btn.open": "Server load",
    "load.btn.refresh": "Refresh",
    "load.speed_btn": "Scan speed",
    "load.speed_tip": "How many volumes run together at night, at the weekend and by day, and how many threads walk one account.\nChange them in 'Scan speed'; the command to measure 8 · 16 · 32 is there too.",
    "load.speed.night": "Weeknight {volumes} vol × {workers}",
    "load.speed.weekend": "Weekend night {volumes} vol × {workers}",
    "load.speed.day": "Daytime {volumes} vol × {workers}",
    "speed.title": "Scan speed",
    "speed.chip.cores": "Cores here {count}",
    "speed.chip.cores_tip": "The walk mostly waits on the file server - the ceiling is the number of volumes and the server, not the cores.",
    "speed.chip.volumes": "Accounts {accounts} · volumes {volumes}",
    "speed.chip.volumes_tip": "Accounts on the same volume run one at a time whatever the setting.\nSplitting one directory further did not get faster; two different volumes doubled the throughput (measured).",
    "speed.chip.engine": "Engine {engine}",
    "speed.field.checkpoint_workers": "Work inside an account (night)",
    "speed.field.checkpoint_workers.tip": "Threads that walk one account (du processes with the du engine). 1-32.",
    "speed.field.nightly_parallel_accounts": "Volumes together, weeknights",
    "speed.field.nightly_parallel_accounts.tip": "How many lanes of accounts on different volumes run together. 1-16.",
    "speed.field.weekend_parallel_accounts": "Volumes together, weekend nights",
    "speed.field.weekend_parallel_accounts.tip": "Volumes together on weekend nights. 1-16.",
    "speed.field.daytime_parallel_volumes": "Volumes together, daytime",
    "speed.field.daytime_parallel_volumes.tip": "Volumes the daytime scan (accounts the night did not finish, 06-21h) runs together. It pauses above the load thresholds. 1-16.",
    "speed.field.daytime_walk_workers": "Threads per account, daytime",
    "speed.field.daytime_walk_workers.tip": "Threads the daytime scan uses to walk one account. 1-32.",
    "speed.field.scan_in_processes": "A process per volume",
    "speed.field.scan_in_processes.tip": "Off means threads in one process, held to one Python core.",
    "speed.preset_tip": "Set work inside an account to {count}",
    "speed.reach_tip": "Upper end of requests on the file server at once - volumes running together (up to the real number of volumes) × work inside an account.",
    "speed.reach.night": "Weeknight {volumes} lanes × {workers} = {requests} at once",
    "speed.reach.weekend": "Weekend {volumes} lanes × {workers} = {requests} at once",
    "speed.reach.day": "Daytime {volumes} lanes × {workers} = {requests} at once",
    "speed.probe": "Measure with 8 · 16 · 32 (read-only)",
    "speed.probe_tip": "Run it in a terminal: it walks the same folder with 1·2·4·8·16·32 threads and 1·2·4·8 processes\nand sums up, in a short code, from which value it stops getting faster. It only reads files.",
    "speed.copy": "Copy command",
    "speed.copied": "Copied",
    "speed.save": "Save",
    "speed.when": "Used from the next scan",
    "speed.view_only": "View only - cannot save",
    "speed.suggested": "Filled in from the load test - save to apply",
    "load.loadtest_btn": "Load test",
    "load.loadtest_tip": "Runs each strength we offer (daytime, 4 · 8 · 16 · 32 per account, night) briefly, weakest first,\nand measures what it puts on the server and what suits day and night. Read only.",
    "loadtest.title": "Load test",
    "loadtest.chip.cpu": "CPU {threads} threads · {cores} cores",
    "loadtest.chip.cpu_threads": "CPU {threads} threads",
    "loadtest.chip.cpu_tip": "{model} · {sockets} socket(s) · {ghz}GHz · {kind}\n{os} · kernel {kernel} · {vendor}\nLike top, one logical CPU is 100% - the CPU chips use the same scale (800% on 80 threads is 10%).",
    "loadtest.chip.memory": "Memory {gb}GB",
    "loadtest.chip.memory_tip": "Swap {swap}GB - above 90% memory counts as a 'memory' problem.",
    "loadtest.chip.nfs_tip": "{mounts} NFS mount(s) under the enabled accounts · vers {versions} · {protos} · rsize {rsize}K · nconnect {nconnect}\n{links} network device(s) up, fastest {link}Gb",
    "loadtest.chip.ours_machine": "= {cores} cores - {pct}% of the server's {cpus} logical CPUs",
    "loadtest.spec.virtual": "virtual machine",
    "loadtest.spec.metal": "bare metal",
    "loadtest.chip.volumes": "{volumes} volumes · {accounts} accounts",
    "loadtest.chip.volumes_tip": "Each step runs one process per volume lane and only reads, fresh folders first\n(walking the same folders again warms the NFS cache and looks lighter).",
    "loadtest.chip.plan": "{count} steps · about {minutes} min",
    "loadtest.chip.plan_tip": "Baseline (nothing running) {base}s, then {seconds}s per strength with {rest}s rest between.\nIf a step overloads others, stronger steps are skipped.",
    "loadtest.seconds_label": "Per step",
    "loadtest.seconds": "{n}s",
    "loadtest.start": "Start",
    "loadtest.start_tip": "Runs weakest first. Stop any time - it finishes the folder it is reading.",
    "loadtest.stop": "Stop",
    "loadtest.view_only": "View-only windows do not run the test",
    "loadtest.scan_running": "A detail scan is running - try after it ends",
    "loadtest.no_accounts": "No enabled accounts",
    "loadtest.step.base": "Baseline",
    "loadtest.step.day": "Daytime",
    "loadtest.step.preset": "Per account",
    "loadtest.step.night": "Night",
    "loadtest.step.weekend": "Weekend",
    "loadtest.step.label": "{names} {lanes}×{workers}",
    "loadtest.step.base_label": "Baseline (idle)",
    "loadtest.step.tip": "{lanes} volume lanes × {workers} walk threads each = {requests} requests at once",
    "loadtest.step.base_tip": "Measured with nothing running - the floor to compare against.",
    "loadtest.state.waiting": "Waiting",
    "loadtest.state.skipped": "Skipped",
    "loadtest.state.skipped_tip": "Not run - a weaker step overloaded others, or the test stopped.",
    "loadtest.state.prepare": "Preparing",
    "loadtest.state.rest": "Resting",
    "loadtest.state.running": "{elapsed}/{seconds}s",
    "loadtest.chip.rate": "{rate}/s",
    "loadtest.chip.rate_tip": "Files and folders walked per second (all lanes)",
    "loadtest.chip.ours": "Ours {pct}%",
    "loadtest.chip.ours_tip": "Our average CPU - like top, one core = 100%. Peak {peak}%",
    "loadtest.chip.rank": "top #{rank}",
    "loadtest.chip.rank_tip": "Our group (window and test processes) as one job - its place in top (median)",
    "loadtest.chip.share": "Share {pct}%",
    "loadtest.chip.share_tip": "Our part of the CPU all processes used meanwhile",
    "loadtest.chip.rtt": "NFS {ms}ms",
    "loadtest.chip.rtt_tip": "NFS round trip (slowest mount) average · peak {peak}ms · baseline {base}",
    "loadtest.chip.blocked": "Others waiting {count}",
    "loadtest.chip.blocked_tip": "Other people's processes stuck in D state, average · most {peak}",
    "loadtest.chip.others": "Others CPU {pct}%",
    "loadtest.chip.others_tip": "CPU used by everything but us (of the whole server)",
    "loadtest.level.ok": "OK",
    "loadtest.level.watch": "Watch",
    "loadtest.level.busy": "Busy",
    "loadtest.chip.level": "Day {day} · Night {night}",
    "loadtest.chip.level_tip": "The day verdict includes others' CPU; the night verdict looks only at what we do to others (NFS round trip, waiting processes, memory).",
    "loadtest.problem.r": "NFS↑",
    "loadtest.problem.d": "Waiting↑",
    "loadtest.problem.c": "Over 1 core",
    "loadtest.problem.t": "top #1",
    "loadtest.problem.s": "No faster",
    "loadtest.problem.m": "Memory",
    "loadtest.problem.k": "Cache",
    "loadtest.problem.x": "Cut short",
    "loadtest.bar.tip": "Whole server CPU - ours {ours}% · others {others}% · idle {idle}%",
    "loadtest.step.lanes": "More volumes",
    "loadtest.chip.plan_range": "{count} steps +{extra} more-volume · about {low}~{high} min",
    "loadtest.best.title": "Best values",
    "loadtest.best.title_tip": "The best strength for each period among those tried - as scan strength fields and values.\nAlso shows the speed against the current setting and our share of the whole server.",
    "loadtest.best.day": "Daytime",
    "loadtest.best.day_tip": "Among strengths whose verdict was no worse than the baseline and whose CPU stayed under one core,\nthe weakest one reaching 87% of the fastest.",
    "loadtest.best.night": "Weeknight",
    "loadtest.best.night_tip": "Among strengths that did not overload others (more volumes included), the weakest one reaching 87% of the fastest\n- if going harder is not 15% faster, it only loads the server.",
    "loadtest.best.weekend": "Weekend · holiday",
    "loadtest.best.weekend_tip": "Weekends and holidays use the same rule as nights (only our effect on others), so the same strength.\nCompared with the current weekend setting.",
    "loadtest.best.waiting": "after the test",
    "loadtest.best.none": "no fitting strength",
    "loadtest.best.none_tip": "Every strength tried overloaded others, or the test stopped before measuring.",
    "loadtest.best.setting": "{name} {value}",
    "loadtest.best.same": "same as now",
    "loadtest.best.gain": "{gain}× of now ({now})",
    "loadtest.best.gain_tip": "In the same test the current {now} did {now_rate}/s, the best {rate}/s",
    "loadtest.best.now_busy": "now overloads",
    "loadtest.best.now_skipped": "now {now}: skipped after an overload",
    "loadtest.best.ours": "us {cores} cores · {pct}% of server",
    "loadtest.best.ours_tip": "Our average CPU {ours}% (like top, one core = 100%) - of {cpus} logical CPUs",
    "loadtest.pick.apply": "Open scan strength with these",
    "loadtest.pick.apply_tip": "Opens the scan strength window filled with the best values - save there yourself.\nWorkers per account is one field shared by weeknights and weekends.",
    "loadtest.code": "Feedback code",
    "loadtest.code_tip": "If copying is not possible, type these three lines (SM T…) - or just the first two (the second is this server's spec).\nThe terminal shows the same band, and again when the window closes.",
    "loadtest.copy": "Copy",
    "loadtest.copied": "Copied",
    "loadtest.band_title": "★ Load test code ★  Hand all these lines (SM T…) to Claude - or just the first two",
    "loadtest.end.done": "Done - all {count} steps",
    "loadtest.end.stopped": "Stopped - after {count} steps",
    "loadtest.end.busy": "Stronger steps skipped - overload after {count} steps",
    "loadtest.end.scan": "Stopped - a detail scan started, after {count} steps",
    "loadtest.end.error": "Stopped on error: {message}",
    "loadtest.end.no_accounts": "No enabled accounts - nothing run",
    "loadtest.last": "Last test {when} · {host}",
    "loadtest.running": "Testing - closing the window stops it",
    "loadtest.stopping": "Stopping - finishing the folder being read",
    "load.range_label": "Range",
    "load.range_days": "last {days} days",
    "load.sort_label": "Sort jobs by",
    "load.sort.cpu": "CPU first",
    "load.sort.mem": "Memory first",
    "load.loading": "Loading...",
    "load.failed": "Could not load: {error}",
    "load.no_samples": (
        "No load samples yet. The collector (every 15 minutes) has to run at least "
        "once before anything is recorded, and judging by hour needs a few days."
    ),
    "load.why.out_of_range": "No samples in this range - the last one was {ago}. Why none since: see the pills below.",
    "load.why.not_collected": "No collection has ever run on this data folder - check that cron runs `smvwp_cli.py collect`.",
    "load.why.old_collector": (
        "df was collected {df_ago}, but not by this version - cron seems to call an old copy in "
        "an old place. Run `./setup_cron.csh` again from the newly unpacked folder."
    ),
    "load.why.no_proc": "The collecting machine ({host}) has no readable /proc, so nothing could be measured.",
    "load.why.blank": "CPU and load could not be read while collecting, so the empty sample was dropped.",
    "load.why.locked": (
        "The scan database was locked while collecting, so the sample was put aside for the next "
        "collection. Hover the pill to see whether a scan was running then."
    ),
    "load.why.pending": "{count} waiting",
    "load.why.measure_failed": "Measuring failed while collecting - hover the pill for the error.",
    "load.why.save_failed": "Saving the sample failed - hover the pill for the error.",
    "load.why.unknown": "What the last collection said: {outcome}",
    "load.why.gone": "The last collection says it saved a sample, but there is none here - this window reads the data folder {data_dir}",
    "load.why.chip.collected": "Last collection {ago}",
    "load.why.chip.never": "No collection record",
    "load.why.chip.samples": "{count} samples · last {ago}",
    "load.why.chip.no_samples": "Never sampled",
    "load.why.outcome.saved": "Sample saved",
    "load.why.outcome.no_proc": "No /proc",
    "load.why.outcome.blank": "Empty sample",
    "load.why.outcome.locked": "Scan DB locked",
    "load.why.outcome.measure_failed": "Measuring failed",
    "load.why.outcome.save_failed": "Saving failed",
    "load.why.outcome.unknown": "Unknown note",
    "load.why.outcome.none": "No note (old version)",
    "load.why.outcome_tip_none": "This collector does not record what it did with the sample.",
    "load.summary": (
        "{samples} samples - other jobs used {idle} CPU while our scan was idle, "
        "{busy} while it ran - {best}"
    ),
    "load.best_hour": "quietest hour {hour} ({verdict})",
    "load.has_room": "has room",
    "load.no_room": "no room",
    "load.mixed_suffix": "  (our scan mixed in)",
    "load.ours_suffix": "  (ours)",
    "load.hours_heading": "By hour - our scan CPU and other jobs CPU. Red rows are already crowded",
    "load.jobs_heading": "Jobs that used the server then",
    "load.jobs_note": (
        "The CPU average covers only the samples where the job made the top list. "
        "It drops out when idle, so it reads higher than a true daily average - do "
        "not read it as what the job normally uses. Click a header to sort."
    ),
    "load.mounts_heading": "NFS mounts",
    "load.mounts_note": (
        "Round trip is how long the filer took to answer; queue is how long the "
        "request waited on our side before it was even sent. A larger queue means "
        "the bottleneck is our RPC slots, not the filer - cutting parallelism there "
        "is exactly the wrong move."
    ),
    "load.queue_tip": "Queue is larger than round trip - the bottleneck is our RPC slots.",
    "load.col.hour": "Hour",
    "load.col.ours_cpu": "Our scan CPU",
    "load.ours_cell_tip": "Average over {samples} samples taken while scanning · peak {peak} (share of the whole server)",
    "load.jobs_heading_ours": "Our scan jobs · other jobs hidden",
    "load.jobs_none_ours": "No scan jobs of ours in this period - 'Show other jobs too' shows everything",
    "load.show_others": "Show other jobs too",
    "load.show_others_tip": "Every job that used the server then (top CPU · memory). Ours carry '(ours)'.",
    "load.impact.no_scan": "No samples with our scan running in this period",
    "load.impact.no_scan_tip": "No scan process of ours was running when the server samples (every 2 minutes) were taken.",
    "load.impact.ours": "Our scan CPU avg {avg} · peak {peak}",
    "load.impact.ours_tip": "Only the {samples} samples taken while scanning - share of the whole server (all cores = 100%).",
    "load.impact.busy": "Server busy while scanning {scan} · without {idle}",
    "load.impact.busy_tip": "Total CPU use - includes ours. The gap is roughly what we add\n(different hours also add to the gap).",
    "load.impact.others": "Other jobs while scanning {scan} · without {idle}",
    "load.impact.others_tip": "CPU used by everything except us. A big drop while scanning may mean we pushed others aside\n(or just different hours).",
    "load.impact.waiting": "I/O wait ours {ours} · others {others} (without scan: others {idle})",
    "load.impact.waiting_tip": "Average number of processes waiting on disk · NFS (D state). If others wait more while we scan,\npeople sharing the filer may have waited on us.",
    "load.col.others_cpu": "Other jobs CPU",
    "load.col.load": "load",
    "load.col.waiting": "Jobs waiting on I/O",
    "load.col.samples": "Samples",
    "load.col.user": "User",
    "load.col.job": "Job",
    "load.col.cpu_peak": "CPU peak",
    "load.col.cpu_avg": "CPU avg",
    "load.col.mem_peak": "Memory peak",
    "load.col.mount": "Mount",
    "load.col.ops": "Requests",
    "load.col.rtt": "Round trip",
    "load.col.queue": "Queued",
    "tree.title": "Browse folders",
    "tree.btn.view_tip": "What is expanded now, as text (indent = depth, full path at the end). Expand more to include more.",
    "tree.btn.open": "Browse folders",
    "tree.btn.expand": "Expand one more level",
    "tree.col.path": "Folder",
    "tree.col.size": "Size",
    "tree.col.share": "Share of account",
    "tree.col.change": "vs last scan",
    "tree.col.files": "Files",
    "tree.col.cold": "Unchanged {days}+ days",
    "tree.cold_tip": "{pct}% of this folder has not changed for over {days} days\nMost recently changed file: {newest}",
    "tree.note.pieced": (
        "This folder was measured in pieces after a timeout. Its size adds up its "
        "subfolders, so files directly inside it are not counted."
    ),
    "tree.note.previous_pieced": "The last scan measured this folder in pieces - compared with what they added up to.",
    "tree.loading": "Loading...",
    "tree.busy": "Already loading.",
    "tree.failed": "Could not load: {error}",
    "tree.no_account": "Pick an account to see its folders.",
    "tree.no_scan": "No detail scan has finished yet. One has to complete before the inside can be shown.",
    "tree.rest": "(files directly in this folder)",
    "tree.more": "({count} more folders)",
    "tree.file": "file: {name}",
    "tree.new": "not in the last scan",
    "tree.legend": (
        "Sizes include the folder itself. When the subfolders add up to less "
        "than their parent, the gap is the files sitting directly in it.\n"
        "Grey rows are computed, not real folders, so they cannot be opened. That "
        "is also why they carry no comparison - there is no guarantee the previous "
        "scan had the same subfolders, so the number would look right and be wrong."
    ),
    "common.yes": "Yes",
    "common.no": "No",
    "common.unknown_value": "Unknown",
    # -- Dashboard ---------------------------------------------
    "app.title": "Storage Manager VWP",
    "app.title_versioned": "Storage Manager VWP · {version}",
    "app.title_view_only": "{title} · view only",
    "app.title_scoped": "{title} · view only · {label}, {count} accounts",
    "dashboard.df_caveat": (
        "* Usage reflects the whole filesystem containing the account path "
        "(df does not report per-account usage)."
    ),
    "dashboard.col.name": "Name",
    "dashboard.col.size": "Used / Total",
    "dashboard.tip.filesystem": "Filesystem: {value}",
    "dashboard.tip.mount": "Mount: {value}",
    "dashboard.tip.used": "Used: {value}",
    "dashboard.tip.total": "Total: {value}",
    "dashboard.tip.free": "Free: {value}",
    "dashboard.col.byte_pct": "Capacity used",
    "dashboard.col.collected_at": "Last collected",
    "dashboard.col.kind": "Kind",
    "dashboard.collect_error_short": "collection failed",
    "dashboard.filter": "Filter by name or path",
    "dashboard.list_filtered": "showing {shown} of {total}",
    "dashboard.list_title": "Accounts",
    "dashboard.list_hint": "Double-click a row for everything about that account",
    "dashboard.time_live_tip": "On screen: df read just now by Refresh · last stored sample {stored}",
    "dashboard.view_only": "View only - not collecting or scanning, just reading the results others wrote",
    "dashboard.view_only_scoped": "View only · {label} - showing {count} of {total} accounts",
    "scan.view_only_tip": "View-only window - scans run from the administrator's cron or window",
    "dashboard.btn.collect_now": "Refresh",
    "dashboard.btn.collect_now_tooltip": (
        "Re-reads usage with df and updates the table. Finishes immediately and puts "
        "no load on the monitored filesystem (directory walks are the 'Detail scan' tab)."
    ),
    "dashboard.btn.accounts": "Accounts / Settings...",
    "dashboard.btn.diagnose": "Diagnostics...",
    "dashboard.btn.reports": "Reports...",
    "dashboard.btn.search": "Search...",
    "dashboard.no_accounts": "No accounts registered. Add one from 'Accounts / Settings'.",
    "dashboard.all_normal": "All accounts normal ({count} accounts)",
    "dashboard.warn_summary": "{count} account(s) at warning or worse - most urgent: {worst}",
    "dashboard.hero_detail": "Highest usage · {account}",
    "dashboard.not_collected": "Not collected yet",
    "dashboard.collect_failed": "Collection failed: {message}",
    "dashboard.measuring": "Checking df {done}/{total} - rows update as each finishes",
    "dashboard.view_only_live": "View only - re-reading current values with df (not saved)",
    "dashboard.already_measuring": "Already reading df - the table updates as it finishes",
    "dashboard.live_elsewhere": "Current df values for {count} (failed {failed}) - cron just collected, so it keeps the record",
    "dashboard.live_view_only": "View only - current df values for {count} (failed {failed}), not saved",
    "dashboard.collecting": "Collecting...",
    "dashboard.collected": "Collection done ({count} accounts)",
    "data.title": "Data folder",
    "data.btn.open": "Data folder…",
    "data.summary": "{total} in all · collected since {since}",
    "data.summary_empty": "{total} in all · nothing collected yet",
    "data.loading_start": "Reading the data folder…",
    "data.loading": "Reading the data folder · {item} ({index}/{total})",
    "data.read_failed": "Could not read the data folder: {message}",
    "data.col.item": "Item",
    "data.col.size": "Size",
    "data.col.count": "Count",
    "data.col.since": "Since",
    "data.col.keep": "Kept for",
    "data.item.config": "Settings (config.json)",
    "data.item.samples": "15-minute usage samples (samples.db)",
    "data.item.scan": "Detailed scan (detail_scan.db)",
    "data.item.search": "Name lists (names/ - name search)",
    "data.item.search_legacy": "Old search DB (search_index.db) - unused, safe to delete",
    "data.item.outbox": "Notifications (outbox/)",
    "data.item.audit": "Notification audit (notify_audit/)",
    "data.item.reports": "Reports (reports/)",
    "data.item.logs": "Logs (logs/)",
    "data.item.state": "State files (notification state, lock, ...)",
    "data.scan.results": "Measurements (size per path)",
    "data.scan.checkpoints": "Work list (checkpoints)",
    "data.scan.large_files": "Largest files",
    "data.scan.runs": "Scan runs",
    "data.scan.load_samples": "Load samples during scans",
    "data.scan.server_samples": "Server load samples",
    "data.scan.usage": "Usage records",
    "data.count.rows": "{count} rows",
    "data.count.files": "{count} files",
    "data.count.accounts": "{count} accounts",
    "data.count.more": "Over {count} rows",
    "data.keep.days": "{days} days",
    "data.keep.generations": "last {count} generations",
    "data.keep.forever": "kept",
    "data.keep.capped": "up to {size}",
    "data.keep.current": "current only",
    "data.keep.per_item": "varies (below)",
    "data.failed": "could not read",
    "data.note": "View only. Old data is cleaned up automatically by collection and scans following the 'Kept for' column; retention is set in Accounts > Advanced settings. The detailed scan DB is one file, so its size is on that row and the rows below count what is inside it.",
    "dashboard.step.open": "opening data files",
    "dashboard.step.samples": "latest usage",
    "dashboard.step.history": "30-day trends",
    "dashboard.step.forecast": "FULL forecasts",
    "dashboard.step.health": "backup check",
    "dashboard.step.scan": "scan status",
    "dashboard.step.plan": "priorities",
    "dashboard.loading_start": "Reading data…",
    "dashboard.loading": "Reading data · {step} ({index}/{total})",
    "scan.loading_accounts": "Reading scan status · account {index}/{total}",
    "dashboard.collected_elsewhere": "Showing what was just collected elsewhere (cron)",
    "dashboard.collected_with_failures": "Collection done ({count} accounts, {failed} failed)",
    "dashboard.collect_error": "Collection error: {message}",
    # -- Collection freshness ----------------------------------
    "freshness.just_now": "just now",
    "freshness.minutes_ago": "{minutes} min ago",
    "freshness.hours_ago": "{hours} h ago",
    "freshness.days_ago": "{days} d ago",
    "freshness.never": "never collected",
    "freshness.stale_summary": "! Collection stopped for {count} account(s) (oldest: {age})",
    "freshness.gappy_summary": (
        "! {count} account(s) collected only {coverage}% of expected samples in the "
        "last {hours}h. cron may not be running, so data is only collected when the "
        "GUI is open (check: crontab -l)"
    ),
    # -- Menu --------------------------------------------------
    "tab.home": "Home",
    "tab.scan": "Detail scan",
    "menu.language": "Language (언어)",
    # -- Detail scan -------------------------------------------
    "scan.headline.running": "{kind} running",
    "scan.headline.running_pct": "{kind} running · {percent}%",
    "scan.headline.idle": "Idle · last run: {status}",
    "scan.headline.never": "Idle · never run",
    "scan.btn.run_now": "Run detail scan now",
    "scan.btn.run_now_tooltip": (
        "Runs immediately regardless of the 22:00-06:00 window. This can load "
        "the target filesystem, so use it carefully during business hours."
    ),
    "scan.btn.stop": "Safe stop",
    "scan.btn.stop_tooltip": (
        "Requests a stop for the running scan. This is not a forced kill - the "
        "scan stops at its next checkpoint and completed work is preserved."
    ),
    "scan.latest_started": "started {started_at}",
    "scan.pending_tasks": "{count:,} task(s) remaining",
    "scan.progress_counts": "{done:,}/{total:,} directories done ({percent}%)",
    "scan.progress_tip": (
        "When a directory times out it is split, which adds tasks and grows the total. "
        "Progress can therefore step back for a moment - that is expected."
    ),
    "scan.paths_under": "paths relative to {root}",
    "scan.status_error": "Cannot read scan status: {message}",
    "scan.account_label": "Account",
    "scan.col.path": "Path",
    "scan.col.current_size": "Current size",
    "scan.col.delta": "vs previous scan",
    "scan.col.delta_dated": "vs {previous}",
    "scan.col.focus": "Mostly in",
    "scan.col.trend": "Trend",
    "scan.trend_tip": "{first} {first_size} → {last} {last_size} ({count} scans)",
    "growth.unmeasured": "not measured last time",
    "growth.unmeasured_tip": (
        "The last scan could not measure this folder (permission or timeout), so its "
        "size then is unknown. It is not called growth."
    ),
    "growth.focus": "{where} ({delta})",
    "growth.focus.new": "{where} (new folder, {delta})",
    "growth.focus.gone": "{where} (gone, {delta})",
    "growth.focus.spread": "spread evenly",
    "growth.focus.files": "files directly in this folder ({delta})",
    "growth.focus.files_in": "files directly in {where} ({delta})",
    "growth.focus.tip": "{delta} of this folder's {total} change happened here ({pct}%)",
    "scan.nth": "scan #{n}",
    "scan.select_account": "Select an account to see its size changes.",
    "scan.no_baseline": "{account}: no completed baseline yet (one full detail scan is required).",
    "scan.growth_caption": "{account}: {current} scan, compared path-by-path with the {previous} scan{notice}",
    "scan.baseline_only_caption": (
        "{account}: only the {current} scan exists so far "
        "(no previous scan to compare, deltas appear after the next scan){notice}"
    ),
    "scan.partial_warning": (
        "! {count} path(s) contain unreadable subdirectories, so their sizes are "
        "under-measured (insufficient permissions). Growth figures may be understated."
    ),
    "scan.cpu_usage": (
        "Last scan CPU: {avg}% avg / {peak}% peak (top scale, 1 core = 100%) "
        "- {system}% of the whole machine"
    ),
    "scan.memory_usage": "Memory peak {peak} ({percent}% of the machine)",
    "scan.failed_warning": (
        "! {count} path(s) could not be measured. Check the reasons below "
        "(if it is a permission problem, request read access or drop the path)."
    ),
    "scan.failed_more": "  ... and {count} more (see the weekly report for the full list)",
    "reports.scan_progress_heading": "[Detail scan progress]",
    # -- Detail scan tab: per-account status --------------------
    "scan.acct.heading": (
        "Select a row to pick that account (top right); double-click to open its size changes."
    ),
    "scan.acct.name": "Account",
    "scan.acct.kind": "Kind",
    "scan.acct.progress": "Progress",
    "scan.acct.pending": "Pending",
    "scan.acct.measured": "Measured",
    "scan.acct.eta": "Est. remaining",
    "scan.acct.last_scan": "Last scan",
    "scan.acct.note": "Notes",
    "scan.acct.never": "never",
    "scan.acct.progress_counts": "{done}/{total} directories done",
    "scan.acct.progress_tip": (
        "Directories done / total. The total can GROW while the scan runs - "
        "slow directories get split into more work. Progress moving backwards "
        "is not a bug."
    ),
    "scan.acct.measured_tip": (
        "How much this scan has actually measured so far. It keeps growing "
        "while the scan runs. This is not the account total - it is what has "
        "been counted up to now."
    ),
    "scan.acct.eta_value": "~{duration}",
    "scan.acct.eta_unknown": "measuring",
    "scan.acct.eta_tip": (
        "A rough figure: the median time this scan actually took per directory, "
        "multiplied by the number left. It is not a precomputed prediction.\n\n"
        "It grows if the remaining directories are heavier than the ones already "
        "done, or if splitting adds work. With too few samples it stays "
        "'measuring'."
    ),
    "scan.acct.note_failed": "{count} failed",
    "scan.acct.note_partial": "{count} partially read",
    "partial.reason.denied": "no permission",
    "partial.reason.stale": "stale NFS handle",
    "partial.reason.io": "I/O error",
    "partial.reason.gone": "gone while scanning",
    "partial.reason.long": "name too long",
    "partial.reason.other": "other",
    "partial.reason_count": "{reason} {count}",
    "partial.band.account": "{name}: {count}",
    "partial.tip.head": "{count} path(s) counted short - what could not be read is left out, so the real size is larger",
    "partial.tip.path": "• {path} - {count} item(s) unreadable",
    "partial.tip.path_unknown": "• {path}",
    "partial.tip.sample": "      e.g. {path} - {reason}",
    "partial.tip.more": "  … {count} more",
    "partial.tip.old": "Which items and why is recorded from the next scan on.",
    "partial.do.denied": "No permission → ask the folder's owner for read access, or drop it from the scan if it need not be seen.",
    "partial.do.stale": "Stale NFS handle → it changed on the server while being read. Usually clears on the next scan.",
    "partial.do.io": "I/O error → may be a storage or NFS problem. Tell the administrator if it repeats night after night.",
    "partial.do.gone": "Gone while scanning → it was deleted mid-scan. Clears on the next scan.",
    "partial.do.long": "Name too long → the path is too long or deep. Open that folder directly.",
    "partial.do.other": "Other → open the example paths directly.",
    "scan.acct.band.caption": "Measured this round",
    "scan.acct.band.sub": "Directories {done}/{total} ({pct}%) · {count} accounts",
    "scan.acct.band.sub_accounts": "{count} accounts",
    "scan.acct.band.share_tip": "{name}: {size} ({pct}%)",
    "scan.acct.band.failed_tip": "Paths that could not be measured - accounts in the note column below, reasons in that account's changes",
    "scan.acct.band.partial_tip": "Paths counted short for lack of permission - the real size is larger",
    "scan.acct.band.pending": "{count} pending",
    "scan.acct.band.pending_tip": "Directories not yet measured this round (sum of the pending column below)",
    "reports.large_heading": "[Files worth a look]",
    "reports.large_caveat": (
        "Listed only when a single file takes 5% or more of the account, "
        "grew 1.5x or more since the last scan, or was absent from the "
        "previous scan's top list. Absent does not mean new - it may have "
        "been smaller then."
    ),
    "large.heading": "{account}: {count} largest files",
    "large.heading_notable": " · {notable} stand out",
    "large.legend": (
        "Orange cells are why a file stands out - {share}% or more of the account, "
        "{ratio}x the last scan or more, not in the last list"
    ),
    "paths.col.owner": "Owner",
    "paths.col.age": "Modified",
    "paths.hint": "Double-click to open a terminal there",
    "paths.table_tip": (
        "Double-click a row to open a terminal (mate-terminal) in that folder (for a file, the "
        "folder it is in). Right-click to copy the path. This tool never deletes anything - "
        "talk to the owner, then clean up from the terminal yourself."
    ),
    "paths.menu.terminal": "Open a terminal here",
    "paths.menu.copy": "Copy full path",
    "paths.btn.copy": "Copy list",
    "paths.btn.copy_tip": "Copy the whole table as text (size, owner, full path) to paste into chat or mail.",
    "paths.btn.view": "View list",
    "paths.btn.view_tip": "Open the whole table as text (size, owner, full path) to select, copy or save.",
    "paths.viewer.title": "List",
    "paths.viewer.hint": "{count} rows - select with the mouse and Ctrl+C, or copy all",
    "paths.viewer.copy_all": "Copy all",
    "paths.viewer.copied": "Copied - paste it into chat or mail",
    "paths.viewer.saved": "Saved: {path}",
    "paths.btn.owners": "Ask owners",
    "paths.btn.owners_tip": "Group this table's paths by owner into a request (total and paths per owner). Copy each person's part into chat or mail. This tool deletes nothing.",
    "paths.owners.head": "Cleanup request - {people} owners, {count} paths, {size} in total",
    "paths.owners.note": "(Check the paths once more before sending. Paths already gone are left out.)",
    "paths.owners.person": "■ {owner}  - {count} paths, {size}",
    "paths.owners.ask": "These paths take a large share of the shared storage. Please clean up what is no longer needed, or tell us if it is.",
    "paths.owners.unknown": "Unknown owner",
    "paths.btn.save": "Save to file",
    "paths.btn.save_tip": "Save the whole table as a .txt file (size, owner, full path).",
    "paths.save.title": "Save list",
    "paths.save.failed": "Could not save: {error}",
    "paths.report.path": "Full path",
    "paths.report.made": "Made: {stamp} (Storage Manager)",
    "paths.owner.gone": "gone",
    "paths.removed": "Removed",
    "paths.removed_tip": "Refresh ({time}) found it missing · its scanned size {size} is left out of the totals",
    "paths.chip.removed": "Removed since scan {count} · {size}",
    "paths.chip.removed_tip": (
        "Refresh looked again with lstat and these are no longer there. They stay at the bottom, out of the totals.\n"
        "Sizes are not re-measured - partial deletions inside a folder show after the next scan."
    ),
    "paths.rechecked": "Rechecked {checked} large files, folders and runs · {gone} removed",
    "paths.recheck_skipped": "{count} left for the next refresh (out of time)",
    "paths.terminal.title": "Terminal",
    "paths.terminal.none": (
        "No terminal program (mate-terminal etc.) was found.\n"
        "The path is copied - paste it after cd in a terminal:\n\n{path}"
    ),
    "large.col.path": "File",
    "large.col.size": "Size",
    "large.col.share": "Share of account",
    "large.col.change": "vs last scan",
    "large.none": "{account}: no file above 100MB yet.",
    "large.no_scan": "Pick an account to see its largest files.",
    "large.new": "not in the previous list",
    "large.reason.share": "takes {pct}% of the account on its own",
    "large.reason.grew": "{ratio}x the previous scan",
    "large.reason.new": "was not in the previous scan's top list",
    "large.tip": (
        "Collected while the walk stats files anyway - the biggest ones "
        "above 100MB.\n\n"
        "'Not in the previous list' does not mean the file is new. All we "
        "know is that it was absent from the previous scan's top list; it "
        "may simply have been smaller then."
    ),
    # -- Durations ---------------------------------------------
    "duration.under_minute": "under a minute",
    "duration.minutes": "{minutes} min",
    "duration.hours": "{hours} h",
    "duration.hours_minutes": "{hours} h {minutes} min",
    "duration.days_hours": "{days} d {hours} h",
    # -- New tasks (request-driven workflow) --------------------
    "reports.new_tasks_heading": "[New tasks]",
    "reports.new_tasks_none": "No new tasks since the previous scan.",
    "reports.new_tasks_no_project_accounts": (
        "No account is marked as a project account, so new tasks were not "
        "checked (set the account kind in Account management and it will "
        "appear from the next report)."
    ),
    "reports.new_tasks_count": "{count} new task(s)",
    "reports.new_tasks_basis": (
        "  Rule: a `*_run_*` directory the previous scan looked for and did not find, "
        "present in this scan"
    ),
    "reports.new_tasks_unverified": (
        "{count} place(s) the previous scan never opened are left undecided "
        "(permission errors, or split subtrees where the scan reached a different depth)."
    ),
    "reports.new_task_stages": "Stages: {stages}",
    "reports.new_tasks_truncated": "  ... showing at most {shown} per account",
    # -- Resource change during the scan ------------------------
    "reports.company_heading": "[What else the server was doing]",
    "reports.company_context": (
        "CPU used by everything except our scan: {cpu} average, {peak} peak - "
        "{blocked} other jobs waiting on I/O on average"
    ),
    "reports.company_col.user": "User",
    "reports.company_col.job": "Job",
    "reports.company_col.cpu_peak": "CPU peak",
    "reports.company_col.mem_peak": "Memory peak",
    "reports.company_alone": "No other job was seen using the server at that time.",
    "reports.company_mount": (
        "{mount} - {ops} ops, {rtt}ms round trip, {queue}ms queued"
    ),
    "reports.company_mount_note": (
        "  Queue larger than round trip means the bottleneck is our RPC slots,"
        " not the filer."
    ),
    "reports.resource_heading": "[Resource change during scan]",
    "reports.resource_run": "{started} · {trigger} · {duration} · {status}",
    "reports.resource_other_runs": "Other runs in the same period (they added load too):",
    "reports.trigger.cron": "automatic (cron)",
    "reports.trigger.gui": "started by hand from the window",
    "reports.trigger.terminal": "started by hand from a terminal",
    "reports.duration_minutes": "{minutes} min",
    "reports.duration_hours": "{hours}h {minutes}m",
    # -- Weekday vs weekend night load comparison ---------------
    "reports.night_heading": "[Night load - weekday vs weekend]",
    "reports.night_intro": (
        "Last {days} days. 'Delta' is the peak measured against that night's "
        "own pre-scan baseline, so nights with different ambient load are "
        "still comparable. A night is classified by the MORNING IT ENDS ON - "
        "Friday night counts as weekend, Sunday night does not."
    ),
    "reports.night_weekday": "Weekday",
    "reports.night_weekend": "Weekend",
    "reports.night_col.kind": "Kind",
    "reports.night_col.count": "Nights",
    "reports.night_col.parallel": "Parallel",
    "reports.night_col.load_delta": "load delta",
    "reports.night_col.iowait_delta": "iowait delta",
    "reports.night_col.load_peak": "load peak",
    "reports.night_col.iowait_peak": "iowait peak",
    "reports.night_col.duration": "Scan time",
    "reports.night_col.date": "Date",
    "reports.night_col.status": "Status",
    "reports.night_hours": "{hours} h",
    "reports.night_caveat": (
        "Figures are medians across nights, so one unusually heavy night does "
        "not skew them. A larger weekend delta is fine IF scan time dropped "
        "too - the same work finished sooner. If load rose and scan time did "
        "not fall, parallel is not paying off on this machine: lower "
        "weekend_parallel_accounts."
    ),
    "reports.night_detail_heading": "Per night",
    "reports.night_detail_more": "  ... and {count} more nights",
    "reports.resource_context": (
        "{samples} samples - {parallel} volume(s) scanned concurrently"
    ),
    "reports.resource_caveat": (
        "These numbers are what this server saw. The real cost of a detail scan is "
        "usually I/O on the file server, which this process cannot observe. "
        "Low CPU with raised iowait and load does not mean there was no load."
    ),
    "reports.resource_timeline_heading": "Timeline (elapsed since scan start)",
    "reports.resource_col.metric": "Metric",
    "reports.resource_col.before": "Before",
    "reports.resource_col.average": "Avg during",
    "reports.resource_col.peak": "Peak",
    "reports.resource_col.delta": "Delta",
    "reports.resource_col.elapsed": "Elapsed",
    "reports.resource_col.accounts": "Accounts",
    "reports.resource_metric.load_avg": "load(1m)",
    "reports.resource_metric.cpu_iowait": "iowait",
    "reports.resource_metric.cpu_busy": "CPU",
    "reports.resource_metric.memory_used": "Memory",
    "reports.resource_metric.scan_share": "Scan share",
    "reports.scan_compared_with": "Baseline: compared with the {previous} scan",
    "reports.scan_heading": "{account} ({run} scan)",
    "reports.scan_progress": (
        "Progress: {done:,}/{total:,} directories done ({percent}%) - {pending:,} pending"
    ),
    "reports.scan_last_path": "Last processed: {when} - {size}",
    "reports.scan_failed_header": "[!] {count} path(s) could not be measured:",
    "scan.close_while_running_title": "Detail scan running",
    "scan.close_while_running_body": (
        "A detail scan is running. Closing the window stops it too.\n\n"
        "Directories already finished are kept; only the one in progress is "
        "redone on the next scan.\n\nClose?"
    ),
    "scan.stopped_on_close": "Stopped {count} running task(s).",
    "scan.btn.progress": "View progress...",
    "scan.btn.progress_tooltip": (
        "Shows how far the selected account has been walked, path by path (read-only)."
    ),
    "scan.current_target": "Now: {account} - {path}",
    "scan.scanning_now": "Detail scan running - {path}",
    "progress.reading": "Reading... (the window stays usable)",
    "progress.title": "Detail scan progress",
    "progress.btn.refresh": "Refresh",
    "progress.summary": (
        "{generation} scan - done {done} / pending {pending} / split {split} / "
        "failed {error} (total {total})"
    ),
    "progress.col.path": "Path",
    "progress.col.status": "Status",
    "progress.col.result": "Result",
    "progress.col.scanned_at": "Processed at",
    "progress.status.pending": "Pending",
    "progress.status.done": "Done",
    "progress.status.split": "Split",
    "progress.status.error": "Failed",
    "notify.urgent_prefix": "Act now",
    "scan.new_path": "New (absent in previous scan)",
    "scan.no_change": "No change",
    "scan.confirm_title": "Run detail scan",
    "scan.confirm_body": (
        "This runs the detail scan now, regardless of the nightly window.\n"
        "The scan walks the whole target filesystem and may add load.\n\n"
        "Continue?"
    ),
    "scan.already_running": "A detail scan is already running.",
    "scan.started": "Detail scan running...",
    "scan.auto_started": "Entered the night window - detail scan started.",
    "cron.ok": "cron: both the collector and the nightly scan are registered.",
    "dashboard.forecast_failed": "Could not compute the FULL forecast (samples are fine).",
    "cron.none": (
        "Nothing is registered in cron - close this window and neither "
        "collection nor the nightly scan will run. Run setup_cron.csh once."
    ),
    "cron.nightly_missing": (
        "The nightly scan is not in cron - with this window closed, nothing "
        "runs at night. Run setup_cron.csh, or turn on 'Nightly auto scan' "
        "in settings."
    ),
    "cron.collector_missing": (
        "The 15-minute collector is not in cron - usage history has gaps "
        "whenever this window is closed, which skews the forecast."
    ),
    "cron.nightly_by_gui": (
        "This window handles the nightly scan (not in cron). Close it and "
        "that night is skipped."
    ),
    "cron.unknown": "Could not check what is registered in cron.",
    "cron.admin": "cron belongs to the administrator ({user}) - a view-only window does not read that crontab.",
    "cron.every_minutes": "every {minutes} min",
    "cron.daily_at": "daily {time}",
    "cron.hourly_between": "{start}-{end}h at :{minute}",
    "plan.title": "Scan plan",
    "plan.hint": (
        "When the detail scan runs over the next seven days - the window in Settings (night "
        "{start}-{end}h, weekends and holidays straight through) laid over this machine's "
        "crontab. Dark cells are the night - full power. Light cells are the day - gentle, "
        "resting under load, only accounts the night left. Yellow cells are night by the "
        "settings but no cron line starts it. The chips above are our three crontab lines."
    ),
    "plan.crontab": "This machine's crontab (our lines)",
    "plan.crontab_unknown": "Could not read crontab: {error}",
    "plan.state.on": "on",
    "plan.state.off": "off - commented out",
    "plan.state.missing": "missing",
    "plan.night": "Night, full · {parallel}",
    "plan.day": "Day, gentle · {parallel}",
    "plan.night_missing": "Night without cron",
    "plan.parallel": "{volumes} volumes × {threads} threads",
    "plan.parallel_weekend": "(weekend {volumes})",
    "plan.guard": "Eases off under load",
    "plan.next": "Next night scan",
    "plan.open": "Night scan window",
    "plan.next_value": "{when} · in {left}",
    "plan.open_value": "until {when} · {left} left",
    "plan.today_at": "today {time}",
    "plan.tomorrow_at": "tomorrow {time}",
    "plan.minutes": "{minutes} min",
    "plan.hours": "{hours} h",
    "plan.hours_minutes": "{hours} h {minutes} min",
    "plan.days": "{days} days",
    "plan.span": "{day} {start}-{end} · {kind}",
    "plan.kind.night": "night (full power)",
    "plan.kind.day": "day (gentle, rests under load)",
    "plan.kind.night_missing": "night, but no cron line starts it",
    "plan.cron.collector": "Collect",
    "plan.cron.nightly": "Night",
    "plan.cron.daytime": "Day",
    "plan.cron.unknown": "cron unknown",
    "plan.cron.unknown_tip": "Could not read crontab ({error}). The plan follows the settings.",
    "plan.cron.admin": "cron · admin {user}",
    "plan.cron.admin_tip": (
        "The administrator ({user}) installs and removes cron (./setup_cron.csh). A view-only window "
        "cannot read that crontab, so the plan follows the settings - check the status (last collection, "
        "latest scan) to see that it runs."
    ),
    "plan.cron.on_tip": "crontab: {line}",
    "plan.cron.window": "window {hour}h",
    "plan.cron.late_tip": (
        "crontab: {line}\nThe window opens at {hour}h but cron starts the scan later - it "
        "starts that much late."
    ),
    "plan.cron.outside_tip": (
        "crontab: {line}\nThis fires outside the window ({hour}h-), so the night run ends as "
        "soon as it starts. Match the crontab time or the window."
    ),
    "plan.cron.setting_off": "off in settings",
    "plan.cron.day_off_tip": "'Scan in the daytime too' is off in Settings - cron starts it and it ends at once.",
    "plan.cron.by_window": "started by the window",
    "plan.cron.off": "off",
    "plan.cron.off_tip": "The line is in crontab but commented out (#): {line}",
    "plan.cron.missing": "missing",
    "plan.cron.missing_tip": "This line is not in crontab. Run ./setup_cron.csh once to add it.",
    "scan.stop_requested": "Stop requested. The scan will stop safely at its next checkpoint.",
    "scan.nothing_running": "No detail scan is running.",
    "scan.not_started": "Detail scan not started: {reason}",
    "scan.finished": "Detail scan finished (status: {status})",
    "scan.failed": "Detail scan error: {message}",
    "scan.window_open": "Nightly window open (about {minutes} min remaining)",
    "scan.window_open_hours": "Scan window open (about {hours} h until it closes)",
    "scan.window_closed": "Outside nightly window (starts {start:02d}:00, ends {end:02d}:00)",
    # -- Accounts dialog ---------------------------------------
    "accounts.title": "Accounts / Settings",
    "accounts.registered": "Registered accounts",
    "accounts.col.name": "Name",
    "accounts.col.path": "Path",
    "accounts.col.owner": "Added by",
    "accounts.col.added": "Added",
    "accounts.col.scanned": "Last scan",
    "accounts.col.kind": "Kind",
    "accounts.parallel_weekday": "Concurrent scans (weekday)",
    "accounts.parallel_weekend": "Concurrent scans (weekend)",
    "accounts.daytime": "Scan by day too (gently, watching load)",
    "accounts.daytime_hint": (
        "Continues the accounts the night did not finish during the day (06-22). One volume "
        "at a time, 2 walker threads, and before each folder it checks the load and rests "
        "while it is above the limits below. Accounts already measured in this day are not "
        "measured again. Started by the daytime cron line (./setup_cron.csh)."
    ),
    "accounts.day_limits": "Load limits",
    "accounts.day_cpu": "Others' CPU",
    "accounts.day_rtt": "NFS round trip",
    "accounts.day_limits_hint": (
        "The daytime scan rests while any is exceeded. Others' CPU is what this machine uses "
        "apart from our scan; NFS round trip is how long the filer takes to answer - when it "
        "rises, people's ls and builds slow down too. At night only the NFS round trip, "
        "others waiting and memory count (others' CPU at night is their batch work, not us). "
        "The verdict in the per-minute terminal line uses the same limits."
    ),
    "accounts.night_guard": "Ease off at night under load",
    "accounts.night_guard_hint": (
        "When the night run overloads (NFS round trip, others waiting or memory over the "
        "limit) for 3 minutes, concurrent volumes step down one level (8 -> 4 -> 2 -> 1 -> "
        "all rest); memory over the limit drops straight to 1. After 15 calm minutes it steps "
        "back up one level at a time. Steps apply between folders - a folder being measured "
        "is finished. Off: the verdict is only printed."
    ),
    "accounts.checkpoint_workers": "Concurrent folders per account",
    "accounts.checkpoint_workers_hint": (
        "How many folders of one account are measured at once. This is what speeds "
        "up a single large account that takes the whole night. Default 8. It sends "
        "that many requests to the file server at once - if the per-account rate in "
        "the run log does not rise, set it back to 4."
    ),
    "accounts.parallel_hint": (
        "How many separate volumes to scan at the same time. 1 keeps the "
        "current one-at-a-time behaviour. Accounts that live on the SAME "
        "volume always run one at a time no matter how high this is - "
        "measurements showed that hammering one volume from several "
        "threads does not go any faster. A weekend night is one that ENDS "
        "on a Saturday or Sunday morning - Friday night counts as "
        "weekend, Sunday night does not (everyone is back on Monday "
        "morning)."
    ),
    "accounts.suffix.accounts": "",
    "accounts.weekend_through": "Scan through the weekend (Fri 22:00 to Mon 06:00)",
    "accounts.weekend_through_hint": "When on, the detail scan started on Friday night keeps going through Saturday and Sunday until Monday morning. A weekend counts as one night, so no account is scanned twice in it.",
    "accounts.holidays": "Scan through holidays",
    "accounts.holidays_hint": "A chosen day runs like a weekend: from 22:00 the evening before until 06:00 the next morning without stopping. Next to a weekend it joins it (a Monday holiday runs Fri 22:00 to Tue 06:00), and one such stretch counts as one night, so no account is scanned twice in it. Chosen days run through even with the weekend switch off.",
    "accounts.holidays.summary": "{count} days · next {next}",
    "accounts.holidays.past_only": "{count} past days",
    "accounts.holidays.none": "None chosen",
    "accounts.holidays.tip_pick": "Click a day in the calendar to add it, click again to remove it.",
    "accounts.holidays.tip_past": "{count} past days (not used for scanning)",
    "accounts.holidays.remove_one": "✕  Remove {day}",
    "accounts.holidays.more": "{count} more - see the calendar",
    "accounts.holidays.remove_past": "Remove {count} past days",
    "accounts.auto_scan": "Nightly auto scan (while this window is open)",
    "accounts.auto_scan_hint": (
        "While this window is open, the detail scan starts by itself once "
        "the night window opens (22:00 by default). It starts once per "
        "night and **stops when you close the window**.\n\n"
        "The cost: if nobody leaves the window open, that night is skipped "
        "entirely. For scans that run with nobody logged in, turn this off "
        "and register cron instead (setup_cron.csh).\n\n"
        "Leaving both on is safe - a lock keeps only one running."
    ),
    "accounts.engine": "Measured by",
    "accounts.engine.python": "Python walk (faster)",
    "accounts.engine.du": "Run du (the old way)",
    "accounts.engine_hint": (
        "How the detail scan measures sizes. The Python walk keeps several "
        "requests in flight so the NFS round trip stops being the limit - "
        "on the target machine the same account took 75-88s with du and "
        "36s with the walk, and the totals matched exactly.\n\n"
        "du runs as a separate process, so nice/ionice can lower its "
        "priority. The walk runs inside this program, where that prefix "
        "does not apply - put 'nice -n 10 ...' on the cron entry "
        "instead.\n\n"
        "If a night goes wrong, switch back to du here; nothing else needs "
        "to change."
    ),
    "accounts.col.backup_link": "Backup account",
    "accounts.kind": "Account kind",
    "accounts.kind_hint": (
        "New tasks (*_run_*) are only detected on project accounts. "
        "Backup accounts grow monotonically by design and must not be read "
        "with the same eye."
    ),
    "accounts.backup_link_none": "(not linked)",
    "accounts.backup_link_needs_backup_account": (
        "No backup account available. Register an account whose kind is "
        "'backup' first."
    ),
    "account.kind.unset": "Unset",
    "account.kind.project": "Project",
    "account.kind.backup": "Data backup",
    "accounts.advanced_settings": "Advanced settings",
    "accounts.name_placeholder": "Account name (e.g. project_a)",
    "accounts.path_placeholder": "Monitored path (e.g. /user/project_a)",
    "accounts.btn.browse": "Browse...",
    "accounts.btn.add": "Add account",
    "accounts.browse_title": "Select monitored directory",
    "accounts.input_required_title": "Input required",
    "accounts.input_required_body": "Enter both an account name and a path.",
    "accounts.add_failed": "Could not add account",
    "accounts.remove_title": "Take off the list",
    "accounts.remove_body": "Take '{name}' off the list?\n\n{keeps}",
    "accounts.menu.tip": "Menu for this account - kind, backup link, take off the list (right-click the row too)",
    "accounts.menu.kind": "Change kind",
    "accounts.menu.backup": "Pick a backup link",
    "accounts.menu.remove": "Take off the list",
    "accounts.menu.remove_keeps": "Folders and files stay as they are - this tool never deletes them. Collected history is kept too.",
    "accounts.count": "{count}",
    "accounts.add_title": "New account",
    "accounts.card.schedule": "Scan schedule",
    "accounts.card.parallel": "Parallel work",
    "accounts.card.collect": "Collect · keep · display",
    "accounts.card.engine": "How to measure",
    "accounts.card.notify": "Alerts · integration",
    "accounts.card.access": "Administrators · account sets",
    "accounts.access_tip": (
        "Only administrators change cron, collection, detail scans and settings - other users get a "
        "view-only window and changing commands stop. An account set opens just those accounts "
        "view-only with 'csh run.csh --userset NAME'."
    ),
    "accounts.admin_users": "Administrators",
    "accounts.admin_users_hint": "OS login accounts (VWP id), comma separated. Empty means jioh.",
    "accounts.admin_note_ok": "You are {user} · administrator ({count} in total)",
    "accounts.admin_note_out": "You ({user}) are not in this list - after saving, your window opens view-only",
    "accounts.admin_out_title": "Leaving the administrators",
    "accounts.admin_out_body": (
        "Your account ({user}) is not in the administrator list ({admins}).\n"
        "After saving, your window opens view-only and you cannot change cron, collection or settings.\n"
        "Save anyway?"
    ),
    "accounts.usersets": "Account sets",
    "accounts.usersets_where": "Shared · usersets.conf",
    "accounts.usersets_where_tip": (
        "Saved to {path} - shared by everyone. Personal sets go in ~/.storage_manager_vwp/usersets.conf "
        "(it wins for the same name)"
    ),
    "accounts.usersets_save_failed": "Could not save the account sets: {error}",
    "usersets.col.name": "Set name",
    "usersets.col.words": "Accounts (name · path, * ? for many)",
    "usersets.col.match": "Matches",
    "usersets.add": "+ Add a set",
    "usersets.remove": "Remove selected",
    "usersets.match": "{count} accounts",
    "usersets.no_match": "No account matches",
    "usersets.unknown": "No account matches: {names}",
    "usersets.bad_name": "Set name '{name}' cannot be used - no spaces or : = # ,",
    "usersets.twice": "Set name '{name}' appears twice",
    "accounts.engine_readonly": "Either way it only reads (ls · du · stat · find)",
    "accounts.changes.none": "No settings changed",
    "accounts.changes.count": "{count} settings changed",
    "accounts.changes.revert": "Revert",
    "accounts.save_failed": "Save failed",
    "accounts.view_only_blocked": "A view-only window does not change accounts or settings - ask the administrator ({admins}) to change them from a window opened with all accounts",
    "accounts.interval": "Collection interval",
    "accounts.cooldown": "Notification cooldown",
    "accounts.retention": "Sample retention",
    "accounts.language": "Display language",
    "accounts.notification_mode": "Notification mode",
    "accounts.notification_command": "Notification command (JSON array)",
    "accounts.notification_webhook": "Notification webhook URL",
    "accounts.quota_command": "Quota command (JSON array)",
    "accounts.suffix.minutes": " min",
    "accounts.suffix.days": " days",
    "accounts.none_selected_title": "No accounts",
    "accounts.none_selected_body": "Register an account first.",
    # -- Readability -------------------------------------------
    "readability.title": "Read permission check",
    "readability.all_ok": "All {checked} directories checked are readable.",
    "readability.all_ok_partial": (
        "All {checked} directories checked are readable (sampled subset only)."
    ),
    "readability.some_unreadable": (
        "{unreadable} of {checked} directories checked are not readable. "
        "Their contents are excluded from size measurement, so sizes will be understated."
    ),
    "readability.truncated_note": "(Large path - only a sample was checked.)",
    "readability.more": "... and {count} more",
    "readability.root_unreadable": "This path itself cannot be read.",
    "readability.register_anyway": (
        "Register anyway? df-based usage and alerts still work correctly; "
        "only detail-scan sizes should be read as a lower bound."
    ),
    # -- Notifications -----------------------------------------
    "notify.mode.outbox": "File outbox",
    "notify.mode.command": "Internal command (stdin)",
    "notify.mode.webhook": "Internal webhook",
    "notify.mode.disabled": "Disabled",
    "notify.message": "[{tier}] {account} ({path}) - capacity {byte_pct} / inode {inode_pct}",
    "notify.growth_message": (
        "[Path growth] {account} - {path} grew by {delta} since the last scan (now {current})"
    ),
    "notify.full_forecast_message": (
        "[FULL imminent] {filesystem} - expected to fill in about {hours}h "
        "(accounts: {accounts})"
    ),
    "notify.surge_message": (
        "[Account surge] {filesystem} - grew {delta} in the last {window}h "
        "(accounts: {accounts})"
    ),
    # -- Forecast display --------------------------------------
    "forecast.column": "Full ETA",
    "forecast.unavailable": "No estimate",
    "forecast.hours": "~{hours}h",
    "forecast.days": "~{days}d",
    "forecast.years": "~{years}y",
    "forecast.within_hour": "within 1h",
    "forecast.pair": "{short} / {long}",
    "forecast.tooltip": (
        "7-day trend: {short}\n30-day trend: {long}\n"
        "Slope over last {window}h: {slope}\n"
        "* Filesystem-wide usage; this is an estimate."
    ),
    "forecast.reason.insufficient_samples": "Not enough samples",
    "forecast.reason.not_growing": "Not trending up",
    "forecast.reason.too_far": "Beyond forecast range",
    "forecast.cell.insufficient_samples": "Few samples",
    "forecast.cell.not_growing": "Not growing",
    "forecast.cell.too_far": "Very slow",
    # -- First run ---------------------------------------------
    "firstrun.title": "Getting started",
    "firstrun.heading": "Welcome to Storage Manager VWP",
    "firstrun.body": (
        "No accounts are registered yet. Review the diagnostics below, then "
        "register the account path you want to monitor.\n\n"
        "Collected data is stored separately from monitored accounts, at:\n{path}\n\n"
        "Monitored paths are never written to or deleted from."
    ),
    "firstrun.add_account": "Register an account",
    "firstrun.later": "Later",
    # -- Diagnostics -------------------------------------------
    "diagnostics.title": "Diagnostics",
    # -- Reports -----------------------------------------------
    "reports.title": "Reports",
    "reports.daily": "Daily report",
    "reports.weekly": "Weekly report",
    "reports.cleanup": "Cleanup candidates",
    "reports.generate": "Generate now",
    "reports.generated": "Report generated: {path}",
    "reports.none": "No reports generated yet.",
    "scan.section_title": "Changes since the last scan",
    "reports.view.accounts": "Account usage",
    "reports.view.list": "List",
    "reports.view.none_hint": "Press 'Generate now' above to make one",
    "reports.view.tab_view": "View",
    "reports.view.tab_raw": "Raw text",
    "reports.view.col.name": "Account",
    "reports.view.col.tier": "Tier",
    "reports.view.col.cap": "Capacity",
    "reports.view.col.inode": "inode",
    "reports.view.col.quota": "quota",
    "reports.view.col.fs": "Filesystem",
    "reports.view.days": "Days",
    "toast.refreshed": "Re-read df now · {count} accounts · {seconds}s",
    "toast.refresh_failed_some": "{failed} could not be read",
    "toast.refresh_error": "Could not re-read - {message}",
    "toast.elsewhere": "Showing values just read elsewhere",
    "toast.report_made": "{kind} made · {file}",
    "reports.view.latest": "Latest",
    "reports.view.local_time": "This machine's time",
    "time.weekdays": "Mon,Tue,Wed,Thu,Fri,Sat,Sun",
    "time.day": "{weekday} {md}",
    "time.day_minute": "{day} {time}",
    # -- Search ------------------------------------------------
    "search.title": "Name search (admin)",
    "search.pin_title": "Admin check",
    "search.pin_prompt": "Enter the admin PIN:",
    "search.pin_wrong": "Incorrect PIN.",
    "search.pin_caveat": (
        "* The PIN limits UI exposure only; it is not an OS permission "
        "boundary or encryption."
    ),
    "search.heading": "Find files and folders by name",
    "search.info": (
        "The nightly size scan keeps the names it saw while measuring an account to the end - no extra pass, "
        "and file contents are never read.\n"
        "A list is from the last full pass over that account, so it can be a few days old. Owner and last "
        "change of each hit are looked up now; if it is gone the owner reads 'gone'.\n"
        "Lists are built with the scanning account's rights, so names in folders you cannot open may show.\n"
        "* The PIN limits UI exposure only; it is not an OS permission boundary or encryption."
    ),
    "search.pin_default": "Default PIN",
    "search.all_accounts": "All accounts (with a list)",
    "search.enable_indexing": "Keep a name list for this account",
    "search.enable_tip": (
        "Once on, names become searchable after the next nightly scan finishes this account "
        "(no extra pass, nights do not get longer).\nTurning it off deletes this account's list."
    ),
    "search.chip.off": "List off",
    "search.chip.none": "No list yet",
    "search.chip.none_tip": "No full pass over this account yet - the list appears once a nightly scan finishes it.",
    "search.chip.list": "{count} names · {when} · {size}",
    "search.chip.lists": "{accounts}/{total} accounts · {count} names · {size}",
    "search.chip.list_tip": "Names · when that pass finished · list file size",
    "search.chip.partial": "Partial",
    "search.chip.partial_tip": "Turned on mid-pass, so the start of that pass is missing - complete from the next pass.",
    "search.chip.collecting": "Collecting next pass",
    "search.chip.collecting_tip": "Names of the pass being measured are being collected - the list switches when it finishes.",
    "search.chip.more": "More",
    "search.chip.more_tip": "Only up to the display limit is shown - add words to narrow it (setting search_result_limit).",
    "search.query_placeholder": "Text in the name - space-separated words must all match (e.g. run_12 .log)",
    "search.query_tip": "Not case-sensitive for English letters. Every space-separated word must be present.",
    "search.scope.name": "In names",
    "search.scope.path": "In full paths",
    "search.scope_tip": "In names: only the file or folder name.  In full paths: parent folder names too.",
    "search.btn.run": "Find",
    "search.not_indexed_hint": "No account keeps a name list - pick an account and turn on 'Keep a name list'.",
    "search.no_account": "No account to search. Register one from 'Accounts / Settings' first.",
    "search.empty_query": "Type some text, then press Enter or click Find.",
    "search.read_failed": "Could not read the name list: {message}",
    "search.searching": "Searching... (the window stays usable)",
    "search.no_results": "No name contains '{query}' (out of {lines} names).",
    "search.no_lists": "The chosen accounts have no list yet - it appears once a nightly scan finishes them.",
    "search.result_count": "{count} found · {seconds}s · out of {lines} names",
    "search.stopped": "stopped midway",
    "search.missing": "No list yet: {names}",
    "search.enabled": "{account}: on - searchable once the next nightly scan finishes this account.",
    "search.disabled": "{account}: off - deleting this account's name list.",
    "search.col.name": "Name",
    "search.col.folder": "Location",
    "search.col.account": "Account",
    "search.col.owner": "Owner",
    "search.col.age": "Last change",
    "search.list_title": "Name search results",
    "search.change_pin": "Change PIN...",
    "search.pin_default_warning": "Still using the default PIN. Changing it is recommended.",
    "pin.change_title": "Change admin PIN",
    "pin.current": "Current PIN",
    "pin.new": "New PIN",
    "pin.confirm": "Confirm new PIN",
    "pin.mismatch": "The new PIN entries do not match.",
    "pin.too_short": "The PIN must be at least {min_length} characters.",
    "pin.current_wrong": "The current PIN is incorrect.",
    "pin.changed": "PIN changed.",
    # -- Detail scan overview (`scan_overview`, `gui/overview_page`) --------------------
    "scan.tab.overview": "Overview",
    "overview.weekdays": "Mon,Tue,Wed,Thu,Fri,Sat,Sun",
    "overview.day": "{weekday} {month}/{day}",
    "overview.part.dawn": "early morning",
    "overview.part.morning": "morning",
    "overview.part.afternoon": "afternoon",
    "overview.part.evening": "night",
    "overview.night.now": "now",
    "overview.night.tonight": "tonight",
    "overview.night.tomorrow": "tomorrow night",
    "overview.night.day_after": "in two nights",
    "overview.night.other": "night of {day}",
    "overview.night.now_label": "now · until {end}",
    "overview.night.summary": "{finished} done",
    "overview.night.summary_carry": "{finished} done · {carry} continues",
    "overview.slot.span": "{start} – {end}",
    "overview.slot.carry": "{start} – continues next night",
    "overview.slot.resumed": "{name} (continued)",
    "overview.age.never": "never",
    "overview.age.today": "today",
    "overview.age.yesterday": "yesterday",
    "overview.age.two_days": "2 days ago",
    "overview.age.days": "{days} days ago",
    "overview.period.doing": "{start} – (in progress)",
    "overview.progress.unseen": "not seen",
    "overview.progress.estimated": "0 / about {total}",
    "overview.size.with_now": "{measured} · now {current} ({delta})",
    "overview.next.done": "done this pass",
    "overview.next.unseen": "path not seen",
    "overview.next.order": "{night} · #{order}",
    "overview.next.later": "later",
    "overview.pass.title": "Every account once",
    "overview.pass.counts": "Directories {done} / {total} · {finished} of {accounts} accounts done",
    "overview.pass.started": "Pass started",
    "overview.pass.estimated": "{when} (estimated)",
    "overview.pass.finish": "Expected to finish",
    "overview.pass.stalest": "Oldest result",
    "overview.finish.done": "This pass is complete",
    "overview.finish.beyond": "more than {nights} nights",
    "overview.finish.value": "{when} · {nights} nights",
    "overview.stalest.value": "{name} · {age}",
    "overview.legend.done": "Done",
    "overview.legend.doing": "In progress",
    "overview.legend.waiting": "Waiting",
    "overview.legend.unseen": "Not seen",
    "overview.legend.width": "Each block is as wide as the account's directory count. Done means finished this pass; a block in progress fills as it is measured. Not seen means the path could not be read - it does not count toward progress.",
    "overview.legend.count": "{label} {count}",
    "overview.segment.tip": "{name} · {state} · {progress}",
    "overview.state.done": "done",
    "overview.state.doing": "in progress",
    "overview.state.waiting": "waiting",
    "overview.state.unseen": "not seen",
    "overview.schedule.title": "Schedule",
    "overview.schedule.hint": "An estimate filled night by night in the order the nightly scan runs (unfinished → never finished → overdue → changed a lot since the scan → oldest)",
    "overview.schedule.empty": "Nothing left - this pass is complete.",
    "overview.schedule.more": "{count} more nights after that",
    "overview.schedule.note": "Times are estimates: the median time per directory last time x directories left. Uneven directory sizes make them drift. Pressing 'Run detail scan now' during the day brings them forward.",
    "overview.accounts.title": "By account",
    "overview.accounts.hint": "A pass that spans nights measures directories on different days - 'Measured' tells you when a result is from. Double-click for everything about the account",
    "overview.col.account": "Account",
    "overview.col.progress": "This pass",
    "overview.col.period": "Measured",
    "overview.col.last": "Last done",
    "overview.col.size": "Measured total",
    "overview.col.next": "Next",
    "overview.size.tip": "Current usage is shown only when it is the account's own (quota, or the account path is a mount point). df reports the whole filesystem, so it is not compared.",
    "overview.runs.title": "Last 7 nights",
    "overview.runs.empty": "No runs recorded yet.",
    "overview.run.completed": "ran to the end",
    "overview.run.paused": "stopped at the morning window end",
    "overview.run.stopped": "stopped by a person",
    "overview.run.error": "ended with an error",
    "overview.run.running": "running",
    "overview.run.done": "{accounts} accounts · {dirs} directories",
    # -- Home (redesign) --------------------
    "home.title": "Storage manager",
    "home.counts": "{accounts} accounts · {storages} storages",
    "home.df.text": "df {time} · {age}",
    "home.df.tip": "The usage shown was read with df at {time} (this machine's clock)",
    "home.df.late": "Late",
    "home.df.gaps": "Gaps",
    "home.collected_never": "Not collected yet",
    "home.dark_mode": "Dark mode",
    "home.tools": "Tools",
    "home.tile.fullest": "Fullest storage",
    "home.tile.fullest_detail": "{account} · FULL in {forecast}",
    "home.tile.attention": "Accounts to look at",
    "home.tile.attention_of": "of {total}",
    "home.tile.attention_chip": "{tier} {count}",
    "home.tile.attention_detail": "{normal} normal",
    "home.tile.scan": "Detail scan · every account once",
    "home.tile.scan_counts": "{finished} of {accounts} accounts done",
    "home.tile.scan_legend": "done {done} · in progress {doing} · waiting {waiting} · not seen {unseen}",
    "home.tile.finish_nights": "{count} left · {nights}",
    "home.tile.finish_left": "{count} left",
    "home.tile.night_count": "{count} {night}",
    "home.tile.change": "Since the last scan",
    "home.tile.change_of": "{count} accounts compared",
    "home.tile.change_grew": "{count} grew · {delta} in all",
    "home.tile.change_shrank": "{count} shrank · {delta} in all",
    "home.tile.change_top_up": "Grew most · {name} {delta}",
    "home.tile.change_top_down": "Shrank most · {name} {delta}",
    "home.tile.change_flat": "No change between the two passes",
    "home.tile.change_tip": "Sum over places measured in both of the last two passes (places missed in either are left out).\nClick for Detail scan › Size changes",
    "home.tile.attention_tip": "Click to show only these accounts in the table below",
    "home.gauge.ticks": "Marks: warning {warn}% · alert {alert}% · emergency {emergency}%",
    "home.view.all": "All {count}",
    "home.view.attention": "To look at {count}",
    "home.view.tip": "Accounts shown in the table - to look at means warning or worse (failed collections left out)",
    "home.view.none": "No account to look at - all normal",
    "home.tonight.title": "Detail scan {night}",
    "home.tonight.window": "{start} – {end}",
    "home.tonight.empty": "Nothing to scan - this pass is complete.",
    "home.tonight.note": "Order: unfinished accounts → never finished → not seen for over {days} days → changed a lot since their last scan (fuller storage first) → finished longest ago. Times are estimates from the per-directory time of past nights.",
    "home.tonight.why_doing": "unfinished · {count} directories left",
    "home.tonight.why_never": "never done · about {count} directories",
    "home.tonight.why_old": "done {age} · {count} directories",
    "home.tonight.why_changed": "Changed {delta} since its scan · {count} directories",
    "home.tonight.end": "~{time}",
    "home.tonight.carry": "continues next night",
    "home.storage_row": "{mount} · {count} accounts",
    "home.scan_line_tip": "This pass: {done} / {total} directories{estimated}",
    "home.scan_line_estimated": " (total estimated from last time)",
    "home.account_share_tip": "This account's size from the detail scan - {pct}% of the storage's used space",
    "home.account_share_unknown": "The detail scan has not finished measuring this account yet",
    "detail.scan_when": "Measured by the {when} scan",
    "tree.band.title": "Account total",
    "tree.root_tip": "{name}\n{size} · {pct}% of the account",
    "scan.size_share": "{pct}% of the account",
    "large.stack_rest": "{count} more · {size}",
    "large.share_tip": "{path}\n{size} · {pct}% of the account",
    "growth.chip.new": "New folder",
    "growth.chip.gone": "Gone",
    "growth.chip.files": "Files here",
    "growth.focus.short": "{where}  {delta}",
    "priority.summary_short": "{count} things - {critical} need action now",
    "priority.chip.no_backup": "No backup",
    "priority.chip.cleanup": "Clean up",
    "priority.chip.big_file": "Big file",
    "priority.chip.surge": "Surge",
    "priority.detail.full_with_fix": "Cleaning up frees {freeable} - {count} tasks with a confirmed backup",
    "priority.detail.full": "Nothing found yet that could be freed",
    "priority.detail.full_shared_with_fix": "{accounts} accounts share it - cleaning up frees {freeable}",
    "priority.detail.full_shared": "{accounts} accounts share it - nothing found yet to free",
    "priority.detail.no_backup": "{count} tasks with no confirmed backup - nothing to restore from",
    "priority.detail.cleanup": "{count} tasks with a confirmed backup can be cleaned up",
    "priority.detail.big_file": "{name} alone is {pct}% of the account",
    "priority.detail.surge": "Grew since the last scan - now {total}",
    "home.tile.attention_failed": " - {failed} failed to collect",
    "home.changes.title": "Size change since the last scan",
    "home.changes.hint": "Click for that account's changes",
    "home.changes.empty": "No two finished passes to compare yet.",
    "home.changes.tip": "{name}: {previous} → {current} ({delta})",
    "home.changes.excluded": "{count} unmeasured place(s) left out on both sides",
    "freshness.strip_tip": "Collected {coverage}% of the last {hours} hours - one cell per hour, a gap means nothing was collected",
    "scan.band.total": "Whole account",
    "scan.band.totals": "{previous} → {current}",
    "scan.band.excluded": "{count} unmeasured left out",
    "scan.band.excluded_tip": "Places unmeasured in either pass are left out of both totals:\n{paths}",
    "scan.band.partial": "{count} partly read",
    "scan.band.failed": "{count} not measured",
    "scan.band.grown": "{count} paths up",
    "scan.band.shrunk": "{count} paths down",
    "scan.band.counts_tip": "Paths in the table below that grew / shrank since the last scan",
    "large.band.title": "{count} big files take",
    "large.band.of": "{sum} of {total}",
    "large.chip.dominant": "{count} dominant",
    "large.chip.grew": "{count} grew sharply",
    "large.chip.new": "{count} not in the last list",
    "tree.chip.when": "{when} scan",
    "tree.chip.compared": "vs {previous}",
    "tree.chip.dirs": "{count} directories",
    "tree.caption_short": "Read from what the nightly scan recorded - nothing is measured again",
    "tree.legend_short": "Grey rows are computed, not real folders - hover for details",
    "dashboard.col.scan": "Detail scan",
    "overview.chip.done": "done {age}",
    "overview.chip.doing": "in progress {done}/{total}",
    # Sidebar and page header (`gui/shell.py`, 2026-12 design).
    "shell.brand": "Storage manager",
    "shell.badge.new": "New {count}",
    "shell.badge.new_runs_tip": "{count} run folders new since the last scan",
    "shell.group.glance": "At a glance",
    "shell.group.manage": "Manage",
    "shell.group.tools": "Tools",
    "shell.reports": "Reports",
    "shell.accounts": "Accounts & settings",
    "shell.version": "version {version}",
    "shell.theme.light": "Light",
    "shell.theme.dark": "Dark",
    "shell.theme.tip": "Screen colours - your choice is kept in {path} as one {name}= line (this user only)",
    "shell.theme.tip_env": "The environment variable {name}={value} is set, so it wins the next time the window opens",
    "shell.tool.load": "Load · scan speed",
    "shell.tool.trend": "Trend",
    "shell.tool.search": "Search",
    "shell.tool.data": "Data folder",
    "shell.tool.diagnose": "Diagnostics",
    "shell.tool.report": "Report issues",
    "report_issue.title": "Report issues",
    "report_issue.how": "Pass the line below to Claude as it is. The details pile up in the log file.",
    "report_issue.none": "Nothing to pass on from this window yet.",
    "report_issue.copy": "Copy line",
    "report_issue.copied": "Copied",
    "report_issue.close": "Close",
    "report_issue.chip.error": "Errors {count}",
    "report_issue.chip.warn": "Warnings {count}",
    "report_issue.chip.slow": "Slow {count}",
    "report_issue.file": "Log file: {path}",
    "report_issue.no_file": "Counting in this window only, no log file",
    "report_issue.file_tip": "Each line has the time, the [SM code] and the message (one file per host, up to three of 1 MB).\nA repeat from the same place is written once a minute with (+N).",
    "report_issue.badge_tip": "Errors {error} · Warnings {warn} · Slow {slow}\nClick for the line to pass to Claude",
    "report_issue.badge_none": "Warnings and errors from this window - a red count appears as they pile up",
    "shell.status.progress": "Progress",
    "shell.status.running": "{kind} running",
    "shell.status.running_detail": "{done} of {total} accounts done",
    "shell.status.next": "Night scan starts {hour}",
    "shell.status.lap": "This round {done} / {total} accounts · {finish}",
    "scan.kind.cron": "Night scan",
    "scan.kind.daytime": "Day scan",
    "scan.kind.gui": "Scan started from the window",
    "scan.kind.terminal": "Scan started from a terminal",
    "scan.kind.other": "Detail scan",
    "now.none": "No scan running now",
    "now.none_tip": "The process holding the scan lock leaves a 'now' note every few seconds (view/now in the data folder). Notes not updated for 2 minutes count as finished.",
    "now.heading": "Scan running now",
    "now.working_heading": "Being measured now: {count}",
    "now.working_none": "No folder being measured (waiting its turn or resting)",
    "now.col.account": "Account",
    "now.col.path": "Folder being measured",
    "now.col.since": "For",
    "now.elapsed.seconds": "{n}s",
    "now.elapsed.minutes": "{n} min",
    "now.elapsed.hours": "{h} h {m} min",
    "now.measured_ago": "measured · {ago}",
    "now.chip.kind_tip": "Night scan is cron (from 22:00), day scan is cron's day line (hourly 06-21), window/terminal scans were started by a person.",
    "now.chip.day_mode": "Day mode",
    "now.chip.day_mode_tip": "Outside the window (people are working): runs with day strength and rests while the load is high.",
    "now.chip.started": "Started {time} · {host}",
    "now.chip.volumes": "{count} volumes at once",
    "now.chip.volumes_tip": "One account per volume (file server group) at a time; accounts on the same volume go in turn.",
    "now.chip.volumes_allowed": "{allowed}/{count} volumes at once",
    "now.chip.volumes_allowed_tip": "Lowered by the night guard - one step down after 3 minutes of overload, back up after 15 minutes of room.",
    "now.chip.workers": "{count} at once per account",
    "now.chip.workers_tip": "How many run at once inside one account (engine {engine} - folders for du, threads for the python walk).",
    "now.chip.processes": "A process per volume",
    "now.chip.processes_tip": "Each volume group runs in its own process (uses several cores).",
    "now.chip.measuring": "Measuring our share",
    "now.chip.measuring_tip": "The scan measures our share (CPU, NFS) every few seconds - empty for the first few seconds. Only on Linux (/proc).",
    "now.chip.ours": "Our CPU {pct}% · {cores} cores",
    "now.chip.ours_tip": "CPU used by our scan ({processes} processes incl. du children and volume processes) - one core = 1.0, {pct}% of the server's {cpus} cores.",
    "now.chip.rank": "top #{rank}",
    "now.chip.share": "{pct}% of CPU in use",
    "now.chip.share_tip": "Our scan's part of all the CPU every process is using right now ({used} cores' worth) - the sum of top's %CPU.",
    "now.top.heading": "top style (one core = 100%) - our scan counts as one line with its du children and volume processes",
    "now.top.line": "{place}. {name} · {user} · {pct}%",
    "now.top.ours": "◀ our scan ({count} processes, biggest {biggest}%)",
    "now.bar.ours": "Our scan - {pct}% of the server's CPU",
    "now.bar.others": "Other jobs - {pct}% of the server's CPU ({idle}% idle)",
    "now.bar.tip": "The server's whole CPU: our scan (dark) and other jobs (faint) - the rest is idle.",
    "now.chip.busy": "Server total {pct}%",
    "now.chip.busy_tip": "CPU use of the whole machine running the scan (ours included).",
    "now.chip.others": "Other jobs {pct}%",
    "now.chip.others_tip": "The server total minus our scan - how much room we leave others.",
    "now.chip.nfs": "NFS {ops} ops/s",
    "now.chip.nfs_tip": "NFS requests of the whole machine running the scan - mostly ours while scanning (a detail scan shows here more than in CPU).",
    "now.chip.verdict": "Verdict {text}",
    "now.chip.verdict_tip": "Verdict of the last server sample (every 2 minutes) - when overloaded, nights lower the volumes and days rest.",
    "now.speed.planned": "▶ {text}",
    "now.speed.planned_tip": "Pressing 'Run now' now runs at this strength (outside the night window: day strength).",
    "now.speed.running_tip": "The running scan uses this strength. A changed strength applies from the next run.",
    "now.speed.btn": "Scan strength",
    "now.speed.btn_tip": "How many volumes together and how many threads per account on weekday nights, weekend nights and days.\nChange it, then 'Run now' right away.",
    "shell.home.sub": "{counts} · df every 15 min · detail scan every night",
    "shell.scan.sub.overview": "One round over every account - how far it got and when it ends",
    "shell.scan.sub.summary": "What the night scan found - click one to open its page",
    "shell.scan.sub.accounts": "This round's progress, measured total and time left per account",
    "shell.scan.sub.growth": "Paths in the chosen account that grew or shrank since the last scan",
    "shell.scan.sub.large": "Large files in the chosen account - Refresh marks deleted ones 'gone'",
    "shell.scan.sub.dirs": "Large folders in the chosen account - Refresh marks deleted ones 'gone'",
    "shell.scan.sub.runs": "Each run folder's total and its change since the last scan",
    "shell.scan.sub.owners": "Every account grouped by owner - who uses how much",
    # Detail scan › cleanup guide (`cleanup_guide`, `gui.guide_page`).
    "scan.tab.guide": "Cleanup guide",
    "shell.scan.sub.guide": "What to free first - confirmed backups first, questions last",
    "guide.band.title": "Cleanup candidates (backup confirmed)",
    "guide.band.title_account": "Cleanup candidates (backup confirmed) · {account}",
    "guide.all_accounts": "All accounts",
    "guide.all_accounts_tip": "The cleanup guide for every account at once - the table gets an account column. Off: only the account picked at the top right.",
    "guide.band.reclaim": "BACKUP folders found on the backup side with the same names and sizes",
    "guide.band.first": "back up first: {count} · {size}",
    "guide.band.review": "to ask about: {size}",
    "guide.health_loading": "Reading the backup check…",
    "guide.empty": "Nothing to clean up shows in the current records. This fills in after a full scan.",
    "guide.chip.no_health": "backup check unread",
    "guide.chip.no_health_tip": "The backup check could not be read, so steps 1 and 2 are empty - unknown, not none.",
    "guide.chip.auto": "found without a link {count}",
    "guide.chip.auto_tip": "No backup account is linked, so accounts that look like backups (role 'backup' or backup/bak in the name) were searched.",
    "guide.chip.coarse": "run name only {count}",
    "guide.chip.coarse_tip": "Items under BACKUP were not recorded, so only the run folder name was matched - item-level from the next scan.",
    "guide.card.numbers": "{count} · {size}",
    "guide.card.none": "none",
    "guide.step.backed_up": "Backup confirmed - candidates",
    "guide.step.backed_up.tip": "Folders under run/BACKUP exist on the backup side with the same names and at least 95% of the size.\nThe project-side BACKUP is a cleanup candidate - check both places before deleting.",
    "guide.step.backup_first": "Back up first",
    "guide.step.backup_first.tip": "BACKUP exists but is missing or short on the backup side.\nIf it disappears now there is nothing to restore from - back it up before any cleanup.",
    "guide.step.idle_runs": "Idle runs",
    "guide.step.idle_runs.tip": "Runs whose newest file is older than the threshold.\nLikely finished tasks - ask whoever made them.",
    "guide.step.cold": "Old big folders",
    "guide.step.cold.tip": "Big folders that are almost entirely (90%+) unchanged for longer than the threshold.",
    "guide.step.large": "Large files",
    "guide.step.large.tip": "Single files over 10 GB. Files inside folders listed in earlier steps are left out.",
    "guide.how.backed_up": "Compare both places, then ask the owner to clean up the project-side BACKUP.",
    "guide.how.backed_up.tip": "This compares names and sizes - it does not prove the contents match.\nUse the check commands below to look at both side by side (read-only).\nThis program never deletes files.",
    "guide.how.backup_first": "Copy the missing items to the backup account, then see whether the next scan shows 'confirmed'.",
    "guide.how.backup_first.tip": "'Missing' means the name is not in the backup side's records.\nIf the backup account is deep, the first night after the update may miss it; the second night finds it.",
    "guide.how.idle_runs": "Unchanged for {days}+ days - ask the maker whether the task is finished.",
    "guide.how.idle_runs.tip": "'Last change' is the newest file under it (from the scan).\nThe owner column says whom to ask; 'request by owner' sends them all at once.",
    "guide.how.cold": "Almost unchanged for {days}+ days - ask the owner whether to keep or clean it.",
    "guide.how.cold.tip": "The old share is what has not changed for longer than the threshold inside that folder.",
    "guide.how.large": "Single big files - check with the owner whether they are still used.",
    "guide.how.large.tip": "Dumps, images and archives are often made once and forgotten.",
    "guide.col.account": "Account",
    "guide.col.target": "Target",
    "guide.col.size": "Size",
    "guide.col.why": "Why",
    "guide.why.mirror": "→ {account}",
    "guide.why.mirror_tip": "Found on the backup side: {path}",
    "guide.why.coarse": "run name only",
    "guide.why.missing": "missing: {names}",
    "guide.why.more": " +{count}",
    "guide.why.short": "backup side {pct}%",
    "guide.why.unseen": "not on the backup side",
    "guide.why.first": "back up first",
    "guide.why.cold": "old share {pct}%",
    "guide.why.age": "last change {age}",
    "guide.why.grew": "{delta} since last scan",
    "guide.list_title": "Cleanup guide - {step}",
    "guide.list_count": "{count}",
    "guide.list_cut": "largest {shown} of {count}",
    "guide.commands": "Check commands (read-only)",
    "guide.commands_tip": "Commands to check the chosen row in a terminal. Only ls, du and find - nothing is changed.",
    "guide.commands_copy": "Copy commands",
    "guide.commands_none": "No row to choose.",
    "guide.brief.button": "Copy briefing",
    "guide.brief.button_tip": "Confirmed-backup candidates grouped by account - paste into mail or chat.",
    "guide.brief.title": "Cleanup candidate briefing",
    "guide.brief.head": "[Backup confirmed - cleanup candidates] {count} · {size}",
    "guide.brief.when": "Scan: {when}",
    "guide.brief.caution": "The folders under run/BACKUP exist on the backup side with the same names and similar sizes. This compares names and sizes - please check both places before deleting.",
    "guide.brief.account": "■ {account} - {count} · {size}",
    "guide.brief.item": "  - {label}  BACKUP {size}\n      {path}\n      → {mirror}{flags}",
    "guide.brief.auto": "found without a link",
    "guide.brief.coarse": "matched by run name only",
    "guide.brief.more": "… {count} more (save the list for all)",
    # Run folders - backup column and big folders inside a run.
    "runs.col.backup": "Backup",
    "runs.backup.backed_up": "on backup account",
    "runs.backup.missing": "not on backup account",
    "runs.backup.partial": "partly on backup account",
    "runs.backup.no_backup_dir": "no BACKUP yet",
    "runs.backup.unseen": "unknown",
    "runs.backup.no_link": "no backup account linked",
    "runs.backup.mine": "BACKUP {size}",
    "runs.backup.mirror": "backup side {size}",
    "runs.backup.not_found": "not found on the backup side",
    "runs.backup.unseen_detail": "BACKUP not recorded",
    "runs.backup.tip": "Backup side: {account}\n{path}",
    "runs.backup.missing_tip": "Not found on the backup side: {names}",
    "runs.inside.title": "Inside {run} - {count} folders over {size}",
    "runs.inside.none": "No folder over {size} is recorded inside {run}",
    "runs.inside.shallow": "The next scan records deeper inside runs",
    "runs.inside.loading": "Reading inside {run}…",
    "runs.inside.hint": "Choose a run to see its big folders here",
    "runs.inside.open": "Inside run",
    "runs.inside.open_tip": (
        "Shows the big folders inside the chosen run (setting detail_scan_run_min_kb, over 1 GB)\n"
        "as a tree. Leave it open and choose another run - it follows. Also on the right-click menu."),
    "runs.inside.window": "Big folders inside a run",
    "runs.inside.col.folder": "Folder",
    "runs.inside.col.share": "Share of run",
}
