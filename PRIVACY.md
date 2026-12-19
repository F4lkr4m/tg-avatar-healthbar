# TG Avatar Healthbar privacy policy

TG Avatar Healthbar is a self-hosted tool for the account owner. The person running the installation controls its configuration, storage and access. The project maintainers do not operate a central service that collects your WHOOP data.

## Data and purpose

With your permission, the app reads WHOOP Recovery and physiological cycles, including daily Strain. WHOOP may return other measurements in these responses, such as heart rate and heart rate variability. The app uses the recovery score, cycle information, score status and, in dynamic mode, Strain to calculate an avatar indicator. Offline access lets it refresh authorization while you are away.

The app uses your configured source images and reads Telegram business connection details and visible profile photos to check ownership, detect changes and manage uploads. The status command can display your measurements locally.

## What other people can see

When you enable publishing, the app sends Telegram a profile image containing the indicator. Anyone who can see your profile photo may infer information about your health or activity. In recovery mode the indicator represents your recovery score directly. No raw WHOOP response is sent to Telegram. Telegram processes the image under its own privacy policy. Earlier images or copies saved by viewers can persist.

## Storage and controls

The host stores credentials, rotating tokens, connection and photo identifiers, an image fingerprint, the latest published HP, cycle ID, timestamps and recovery information for interrupted operations. A pending JPEG is normally removed after a confirmed publication. Source images, exported previews, state files and backups can remain until you delete them. The app does not intentionally store raw WHOOP API responses, sell data or use it for advertising. Host administrators can access files on the machine.

To stop processing, stop the container, revoke the integration in WHOOP and disconnect the bot in Telegram. To erase local data, remove the installation's credentials, state, images, previews and any backups you control. Remove published images separately in Telegram. Revoking access alone does not delete existing images or files.

## Contact

For privacy questions contact the operator of your installation. For software issues use the [project repository](https://github.com/F4lkr4m/tg-avatar-healthbar). Never post personal measurements, credentials or authorization links in public issues.
