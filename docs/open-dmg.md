# Opening a Mac app from a disk image

Use a trusted local, unencrypted, single-volume `.dmg` on an interactive Mac.
Select the exact top-level `.app` you recognize. Rocket does not open a
`.pkg`, install software, or choose the first app for you. It will not run
a Mac app on Linux or Windows. This is native execution, not a sandbox.

1. Rocket mounts the image read-only without opening it in Finder, lists
   supported app bundles, and ejects the image.
2. After your selection and trust confirmation, Rocket checks that the image
   still matches the original SHA-256. It requires a matching architecture,
   checks [the signature and macOS policy](https://developer.apple.com/library/archive/technotes/tn2206/_index.html),
   and asks [Launch Services](https://developer.apple.com/documentation/coreservices/launch_services)
   to open that app. A refused check is not overridden.
3. Quit the app to finish. A successful open request is not proof the app
   rendered a window. If Rocket stops waiting, the app may still be running.
   If it reports a busy disk, quit the app and eject the image in Disk Utility.
   Rocket never forces an eject.

On a Mac, verify a known, signed, compatible app by checking that its window
appears, it exits normally, and the volume disappears. The automated tests
use inert app headers and mocked Apple tools; they do not prove a real launch.
