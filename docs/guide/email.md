# Email

With email set up, someone who forgets their password gets a link to choose a new one. Lumiverb emails nothing else. Without it, the server admin [sets a new password on the server](users-and-roles.md#passwords).

## Set it up

A server admin, once for the whole server:

1. Open **Settings › Email**. **Send with** lists the installed plug-ins that send email: [SMTP](#smtp), the default, [Resend](#resend), and any you've added.
2. Fill in what it asks for, and the address email comes from.
3. Click **Save**. Lumiverb asks for your password: whoever decides where reset links go could get into anyone's account.
4. Click **Send me a test email**. It goes to the address you sign in with.

**Turn off** stops all email. What you filled in is kept for next time.

## SMTP

SMTP works with nearly every mail server: your email provider's, or your own. It tells you what to fill in.

| Setting | What to know |
|---|---|
| Mail server | Its name, such as `smtp.example.com` |
| Encryption | STARTTLS usually goes with port 587, and TLS with 465. Choose None only for a mail server on this machine or your own network: the password and the reset links travel unencrypted |
| Port | If your hosting company blocks 587 and 465, many services also take 2587 or 2525 |
| User name | Often your email address. Leave it empty if the server asks for none |
| Password | Many providers want one made for apps, not the one you sign in with |

The mail server's certificate has to be one this computer trusts, for the name you typed. If it isn't, nothing is sent, the password included.

## Resend

[Resend](https://resend.com/) is an email service. Lumiverb reaches it as it would a website, so it works where a hosting company blocks mail ports, as DigitalOcean does. You need a domain of your own.

1. In Resend, add your domain and follow its steps to verify it.
2. Under **API Keys**, make a key. **Sending access** is enough.
3. In Lumiverb, paste the key, and use a from address at that domain.

## Where the links lead

A reset link opens the address people use for your Lumiverb. Settings › Email shows it.

- **On a Mac**, it's the address in **Settings › Network**. Until [other devices are let in](network.md#a-mac-this-mac-only-at-first), links open on that Mac only.
- **On Linux**, it's `APP_HOST` in `/etc/lumiverb/env`, which the installer sets from `--domain`. After changing it, run `sudo systemctl restart lumiverb-api`.

## If no email comes

Look in the spam folder first. Then look at **Settings › Email**, which says why the last one wasn't sent. The Admin page has the same in its Email row.

| It says | Try |
|---|---|
| … isn't taking email on port 587, or nothing answered | The port may be blocked: use another, or Resend |
| … didn't accept the user name and password | Make a password for apps at your email provider |
| … doesn't offer STARTTLS | Choose TLS, usually with port 465 |
| … certificate isn't one this server trusts | Use the mail server's own name, not its number or another name for it |
| The domain isn't verified | Finish verifying it in Resend, and use a from address at that domain |

Only someone with an account here is sent a link. The sign-in page says the same for any address, so it never tells a stranger who has one.

Lumiverb gives up on an email after 30 seconds. `LUMIVERB_EMAIL_TIMEOUT_SEC=60` in the env file gives it longer, and `0` takes the limit away.

## Another way to send it

What sends email is a [plug-in](plugins.md), so another service can be added without changing Lumiverb. [Install one](plugins.md#install-one) that sends email, and Settings › Email lists it. It sees every reset link, so install only one you trust. [Writing a plug-in](../writing-a-plugin.md) says how to make one.
