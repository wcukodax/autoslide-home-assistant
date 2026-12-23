# Autoslide for Home Assistant (beta)

Control an [Autoslide](https://www.autoslide.com) automatic sliding door from Home Assistant, through the same cloud service the Autoslide app uses.

**You need** an Autoslide door with Bluetooth and an AutoPlus Gateway, both already working in the Autoslide app.

So far this has been tried on one door (product ASD1AUS0005, firmware 1.10.115). If yours is different, please open an issue and say whether it works.

## What you get

- **Lock:** lock (Secure mode) and unlock (Auto mode), with jam alerts.
- **Hold open:** a switch that keeps the door open. Turn it off to go back to Auto.
- **Mode:** Auto, Hold open, Pet or Secure.
- **Door:** shows open or closed, and opens or closes the door. Opening holds the door open for about 5 seconds, then goes back to the mode it was in.

Changes arrive live, with a check every 5 minutes as a backup.

## Install

1. In HACS, open the three-dot menu and choose **Custom repositories**. Add `https://github.com/wcukodax/autoslide-home-assistant` with the type **Integration**.
2. Download **Autoslide**, then restart Home Assistant.
3. Go to **Settings > Devices & services > Add integration**, pick **Autoslide**, and sign in.

**Stand at the door with the doorway clear the first time you use it.** Unlock puts the door in Auto, so it can open by itself.

### If you use "Sign in with Apple"

The easy way is to add a password to your account.

1. On a computer, open [aus-prd-web.unikey.com](https://aus-prd-web.unikey.com) and choose **Continue with Apple**.
2. Go to **My Account > Sign-In Options > Set Password**. Note the email address it shows, which may end in `privaterelay.appleid.com`.
3. Follow the email you get, then use that address and your new password in Home Assistant.

Or choose **Sign in with Apple** in Home Assistant and follow the steps there.

## Good to know

- This is unofficial. It is not made or supported by Autoslide or UniKey, and a change on their side can break it.
- It needs the internet. If their service is down, so is this.
- Your password is used once and not saved. Home Assistant stores a sign-in token instead.
- If Autoslide ends your session, Home Assistant asks you to sign in again.

## Getting help

Open the integration in Home Assistant, choose **Download diagnostics**, and attach the file to an issue. Names, emails, IDs and tokens are removed, but look it over yourself first.

## Tests

`pip install pytest-homeassistant-custom-component && pytest`

## Credits

[aiokevoplus](https://github.com/dcmeglio/pykevoplus) showed how UniKey's service works for Kevo locks. This integration was written with Claude.
