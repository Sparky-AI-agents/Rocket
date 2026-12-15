# One-shot Rocket compatibility proof on GitHub Linux

This branch tests two reviewed release packages only: Notepad++ 8.8.6 via Wine and Hex Fiend 2.8 via Darling. Success requires the original app process and its attributable, rendered window; recognition or download alone is not a pass. This does not make ordinary .dmg opening in the Rocket desktop work on Linux.

Only standard GitHub-hosted Linux runners on this public repository are selected. Jobs time out after 8 and 10 minutes, and there are no saved Actions artifacts, credentials, repository settings changes, paid runners, PR or schedule triggers. Evidence is in the job log. The workflow is confined to this test branch; don't copy it to main or rerun it automatically.

Darling's graphical support is experimental. The official pinned nightly can expire; a missing or mismatched package is a failed test. This is a compatibility-layer experiment, not a Mac VM or proof all apps launch.
