# Users and access

Sign-in, registration, password changes, user administration and session invalidation.

## Signing in and registering

The public pages share Verwalino branding, labelled form fields and the Klar design.
Sign in with your email address and password. During the request the fields are
disabled and the button reads “Anmeldung läuft …”. A failed request keeps the email
and password for correction; the error receives focus and scrolls into view.
Your personal design loads after you sign in.

Hosted login offers “Konto erstellen”. Enter the organization, your name and email,
then choose and repeat a password with 12–128 characters. Mismatching passwords
are explained before submitting. While registration runs, the form stays visible
and disabled. Its generic receipt asks you to check your email and spam folder;
it preserves the existing ten-minute resend rule and offers “Erneut senden”.
A resend failure keeps the receipt available.

The confirmation page asks for the password chosen during registration. A mistyped
password keeps the link available for another attempt. Invalid links require a
new registration request. Self-hosted login has no “Konto erstellen” action. “Passwort vergessen?” appears
when mail is available.

## Choosing your personal design

Open “Einstellungen” from the top bar or the navigation's “Persönlich” group.
Every signed-in role, including read-only, can choose **Klar** or **Warm**.
Klar is the default for new and existing accounts: pale side navigation and blue
accents. Warm uses petrol horizontal desktop navigation, cream surfaces and
property cards. On phones, the navigation stays at the top; the menu contains all
other areas available to your role.

Choose a preview and press “Design speichern”. Until the server confirms, the
choice is marked “Noch nicht gespeichert.” and the previous design stays active.
Failed saves retain the choice for another attempt. A failed initial load offers
“Erneut laden” and does not overwrite an existing saved preference. A successful
save applies immediately without clearing work on the current page.

The choice belongs to your user account, survives reloads and future logins, and
does not change a colleague's design. Both designs provide the same functions and
permissions. No additional appearance options or browser-local preferences exist.

## Recovering a forgotten password

When mail delivery is configured, select „Passwort vergessen?“ on the login page
and enter your email address. The same receipt appears whether an address has an
account. An active account with a matching membership receives a link valid for
one hour; ambiguous addresses receive no link. Open it and enter the new password
twice, then sign in with that password. A successful reset ends all existing
sessions and sends a confirmation email. Requesting another link invalidates the
previous one. An expired or used link requires a new request; a temporary server
failure keeps the link available for retry.

## Changing your own password

After sign-in, „Passwort ändern“ (change password) in the top user bar opens the
dialog for current password, new password, and confirmation. A wrong old password
and an invalid new password are shown in the dialog. After a successful change,
the user is signed out; then sign in again with the new password. The local browser
flow is repeatable with
`scripts/acceptance/t14_password_browser.cjs` against `scripts/dev-local.sh`
(existing Playwright via `HV_PLAYWRIGHT_PACKAGE`, Chrome).

## Second factor for your account

In „Einstellungen“, the „Zweiter Faktor“ card sets up an authenticator app:
„Zweiten Faktor einrichten“ shows a QR code (or the plain secret for manual
entry); after confirming with the current 6-digit code, ten one-time
Wiederherstellungscodes (recovery codes) appear once — save or print them
before pressing „Fertig“. From then on, sign-in asks for „Code aus der
Authenticator-App“ after the password; without the phone, a recovery code
works exactly once; the sign-in then says how many remain and continues with „Weiter“. A wrong code counts
like a wrong password towards the lockout. In the hosted offer the second
factor is mandatory: an account without it sees only the enrolment page until
setup is complete. This also holds while the organization is in the seven-day
cooling-off period of a deletion, in which it is otherwise read-only: the
enrolment stays possible, and with a confirmed factor the administrator can then
cancel the deletion. Signing in, with an authenticator code or a recovery code, also
stays possible; every other change waits until the deletion is cancelled. An administrator resets a lost factor in the user
management („Zweiten Faktor zurücksetzen“); the person enrols again at the
next sign-in.

A sole OWNER_ADMIN who lost the device **and** all recovery codes cannot get back
in through the application: no other administrator can reset the factor. Store
the recovery codes at enrolment. If they are lost anyway, the operator of the
installation resets the factor on the host, with no web route involved. On a
portable installation in local HTTP mode, from the checkout:

```sh
VERWALINO_ALLOWED_HOSTS=localhost,127.0.0.1 VERWALINO_COOKIE_SECURE=false \
VERWALINO_COOKIE_NAME=hv_session \
docker compose --project-name verwalino --env-file .env.selfhost \
  -f infra/docker-compose.yml --profile ops \
  run --rm --no-deps -T bootstrap reset-second-factor \
  --email admin@example.org --reason "<date, channel, ticket>"
```

HTTPS mode, proxy mode and the hosted server use other values for the three variables and
their own paths; both calls are in
[DEPLOY.md](../../DEPLOY.md#second-factor-reset-by-the-operator). The command
removes the factor and the recovery codes of that sign-in address, ends the
account's open sessions and writes one audit event with the stated reason. The
reason names the request (date, channel, ticket reference), never a person's name
or contact detail, a code or a password: the event stays in the audit log after
the organization is erased. An unknown address changes nothing. Afterwards the
hosted account enrols again before it reaches the application; a self-hosted
account signs in with the password alone. A hosted operator runs it only after
the request came from the account's own sign-in address and was confirmed
through the second contact stated in the legal notice; self-hosted, whoever has
shell access to the host does.

## User management

T57 introduced this workflow.

When mail delivery is configured, the „Benutzer“ page additionally offers
„Benutzer einladen“. Enter an e-mail address and a role and send the invitation;
the colleague receives an e-mail with a link that is valid for 72 hours and can be
used once. The link opens a public page where the colleague sets a password and is
then signed in-capable with the invited role; no admin-chosen password travels by
chat or phone. An address that belongs to a user of any organization is refused
with the same message as in user creation, „Diese E-Mail-Adresse kann nicht
verwendet werden.“, wherever the address is used (also in the own organization), so
an invitation can never collide with an existing sign-in and never says whose
address it is. So that the form cannot be used to find out which addresses exist,
those refusals count like the refusals of user creation (see below), and an
administrator whose 20 refusals within ten minutes are used up, or whose organization's
20 refusals are, waits ten minutes: the next invitation (with any address, also a free
one) answers „Zu viele abgelehnte Versuche, einen Benutzer einzuladen. Bitte versuchen
Sie es später erneut.“ Refused invitations send no mail and do not use up the
invitation limits per address and per IP. The note that an invitation is already open
for an address does not count. Only an administrator's request for the own
organization can ask the database whether an address is taken; any other caller, a background worker
included, gets the same refusal for every address.
An organization can send one address an invitation and two resends per hour; the next
one answers „Zu viele Einladungen für diese Adresse. Bitte versuchen Sie es später
erneut.“, whatever other organizations have done: nothing in an answer says that
another organization invited the address. So that nobody is flooded with mail, an
address also receives at most three invitation mails per hour from all organizations
together. If other organizations have used these up, the invitation is shown as
sent like any other, in „Offene Einladungen“ and with its validity, but no mail
goes out, and none is sent later by itself. Nothing tells the administrator that this
happened, because that would reveal the other organizations' invitations. When an
invited person reports that no mail arrived, use „Erneut senden“: it sends the mail
with a new link once the hour after the third mail has passed, and a resend before
that is answered the same way and sends no mail either.
„Offene Einladungen“ lists pending invitations with validity and
offers „Erneut senden“ (issues a new link, invalidates the old one and makes the
resending administrator the inviter) and „Widerrufen“. Issuing, resending and
revoking are audit-logged, without the invitee's address. Finished invitations
(accepted, revoked or expired) can be deleted seven days after they finished. The
deletion has no schedule of its own: it is the shared cleanup of password-reset
requests, at most 100 finished invitations per run, which the application starts
after each invitation an administrator creates and after every 100th
password-reset request per web process. It also covers an organization in its
erasure period. An installation where nobody invites and nobody requests a
password reset keeps finished invitations, with the invitee's address, until the
next such request.
Without a configured mail server no invitation card appears and user creation works
only with an admin-chosen password.

Admins create users in the „Neuen Benutzer anlegen“ card. Its persistent labels
are „E-Mail“, „Name“, „Startpasswort“ and „Rolle“; email and a 12–128-character
initial password are required. Fields stack on phones and remain inside the card.
Tab through the fields, choose the role and submit „Benutzer anlegen“ with Enter.
While creation is pending the fields and submit action are disabled. A failed
request keeps all entries for correction or retry; success clears the form and
refreshes the user list with the chosen role.
An address that already signs in to any organization is refused with the same
message, wherever it is used; that message never says whose address it is. So that
the form cannot be used to find out which addresses exist, an administrator whose
creations were refused 20 times within ten minutes has to wait: the next creation
(with any address, also a free one) answers „Zu viele abgelehnte Versuche, einen
Benutzer anzulegen. Bitte versuchen Sie es später erneut.“ and works again ten
minutes after the 20th refusal. Only refusals count: successful creations do not.
They are counted per administrator and per organization, so the 20 refusals are shared
by all administrators of an organization, who all wait when they are used up (another
organization's administrators are not slowed down), and creating more administrator
accounts does not raise the bound. Mistyping a colleague's address a few times is
never throttled. Creating and inviting count into the same 20: an administrator who has
used up the refusals in one form waits in the other form too, so that using both forms
does not double what can be tried.

Under „Benutzer“ (users), admins edit role and active status or set a new
password (12–128 characters). Deactivation requires a confirmation; deactivating or
downgrading oneself is blocked. A reset sends no email and
never displays existing passwords. Roles take effect on the next request;
read-only hides business write actions, while managing one's own password remains available.

Reset, changing one's own password, and deactivation revoke existing cookies
via a persistent session generation. Reactivation does not revive old cookies.
The live check is performed again under the ACL lock; role/active changes
and non-sensitive audit data are stored atomically. The actual local
desktop/smartphone flow is `scripts/acceptance/t57_users_browser.cjs`.
Signing out ends only the presented session on the server (a copied cookie is refused
afterwards; the user's other sessions stay valid). The sign-out accepts any validly
signed session cookie up to 30 days old, regardless of the configured maximum age at
that moment, and records it unless the user no longer exists or the organization is being
erased (such sessions cannot authenticate anyway). Authentication still follows
`session_max_age_seconds` (7200 s by default). A recorded sign-out is kept for at least
30 days plus five minutes after the cookie's issue, so raising the setting (including
restoring it after a temporary reduction) revives no cookie that was signed out on this
build or a later one. A sign-out made on an earlier
build (v0.5.1 and before) was remembered only for the maximum age of that
time plus five minutes and its row may already be gone: do not raise the setting within
30 days of the upgrade (rotating `session_secret` is not a remedy: it also breaks every
second factor and every stored AI key, see
[DEPLOY.md](../../DEPLOY.md#rotating-the-session-secret)). The setting is refused above 30 days at start-up. Finished rows are removed in bounded batches of 500 after a sign-out has
answered; a sign-out never waits for the cleanup
([architecture 4.3](../architecture.md#43-loginsession-approach-recommendation-decision)).
The authenticated generation is also retained in later knowledge/plan transactions;
the isolated review runtime may only verify sessions, not look up
passwords. Unknown legacy roles are displayed as invalid and rejected at login,
not silently converted into a valid role.
