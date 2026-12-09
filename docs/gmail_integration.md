# Gmail enrollment notifications

The notification service uses a dedicated Gmail sender authorized with the
`https://www.googleapis.com/auth/gmail.send` scope. Authorization and the live
send test are separate commands. Importing the service does not load
credentials, launch OAuth, or contact Gmail.

## Future manual setup

1. In Google Cloud, choose a project and enable the Gmail API.
2. Configure the Google Auth Platform consent screen and audience. For an
   external app in testing, add the sender account as a test user. Add only
   the Gmail send scope under Data Access.
3. Create an OAuth client of type Desktop app. Save the downloaded JSON
   outside the project at
   `~/.config/university_registration/gmail/credentials.json`. Keep that
   directory private (mode `0700`) and the file readable only by its owner
   (mode `0600`).
4. From the project root, run the command below on a machine with a local
   browser and the project environment. Sign in as the intended email sender.
   The loopback callback is local to the machine running the command. The CLI
   creates `~/.config/university_registration/gmail/token.json` with mode
   `0600` and refuses to overwrite an existing token. If reauthorization is
   needed, move the old token to a private location first.

```bash
/home/xin/miniforge3/envs/database_final/bin/python -m gmail.oauth_setup --authorize
```

Use the same OS account for authorization and backend execution. The backend
loads only the saved token. It refreshes expired access tokens in memory.
Testing-mode OAuth grants may require reauthorization. Keep both JSON files
private and outside Git and delivery archives. See the
[Google Gmail API quickstart](https://developers.google.com/workspace/gmail/api/quickstart/python).

The environment needs `google-api-python-client`, `google-auth-httplib2`, and
`google-auth-oauthlib`. The project requires no Gmail configuration for its
mocked tests.

## Future live send

After authorization, the following command explicitly sends one test email.
Replace the example address with an inbox you control.

```bash
/home/xin/miniforge3/envs/database_final/bin/python -m gmail.gmail_service send-test --recipient your-inbox@example.com
```

The CLI prints a JSON result and exits nonzero on failure. Successful results
include `data.message_id`. Error codes include `invalid_recipient`,
`invalid_message`, `missing_credentials`, `invalid_token`,
`authorization_error`, and `gmail_api_error`.

## Student Backend integration

Resolve the address and enrollment details on the server using the
authenticated student's record. Invoke the notification only for a successful
enrollment, after PostgreSQL has committed. A rolled-back transaction must
never trigger an email.

```python
from gmail.gmail_service import GmailNotificationService

# The enrollment transaction has committed successfully.
result = GmailNotificationService().send_enrollment_confirmation(
    recipient=student_email,
    student_name=student_name,
    course_code=course_code,
    course_title=course_title,
    section_number=section_number,
    term=term,
)
```

Treat notification failure as separate from enrollment success. In a Web
backend, this synchronous call can run in a post-commit job. An API or
transport failure can leave delivery uncertain, so avoid blindly retrying a
send that might already have been accepted.
