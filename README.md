# Smart Calendar AI

A local Streamlit app that connects to a Google Calendar and lets you create, view, edit, and delete events. It can also prepare an event draft from a Marathi or English sentence using the OpenAI API.

## Features

- View the next events from the primary Google Calendar.
- Create events manually or from a natural-language request.
- Review AI-parsed details before saving.
- Choose a reminder for new events.
- Detect overlapping events and require confirmation before creating a conflict.
- Edit or delete events. Deletion requires a confirmation checkbox.
- Use Desktop OAuth locally or configure a Web OAuth client for deployment.

The app uses the `Asia/Kolkata` time zone.

## Local setup on Windows PowerShell

```powershell
cd "C:\Users\Nilesh\Smart_Calender_AI Porject"
python -m venv venv
.\venv\Scripts\python.exe -m pip install -r requirements.txt
```

Put the Google OAuth **Desktop** client JSON beside `app.py` and name it `credentials.json`. In Google Cloud, enable Google Calendar API and add your Google account as a test user if the OAuth app is in Testing mode.

To enable AI event drafting, copy `.streamlit\secrets.toml.example` to `.streamlit\secrets.toml`, then put your OpenAI API key in that file. Keep the real key private; API usage may incur charges.

## Run locally

```powershell
.\venv\Scripts\python.exe -m streamlit run app.py
```

If the browser does not open automatically, visit `http://localhost:8501`.

## Deployment preparation

For deployment, create a Google **Web application** OAuth client in the same Google Cloud project. After Streamlit Community Cloud gives you the app URL, set its exact HTTPS URL as the client's authorized redirect URI and add these values to the deployment's Streamlit secrets:

```toml
OPENAI_API_KEY = "your-openai-key"

[google_oauth]
client_id = "your-web-client-id"
client_secret = "your-web-client-secret"
redirect_uri = "https://your-app-name.streamlit.app/"
```

Keep the GitHub repository private and the Streamlit app private. This deployment mode is for one private app owner because the Google refresh token is stored on the app server. Do not invite other viewers or make the app public; multi-user support requires separate token storage for each user.

Never commit `credentials.json`, `token.json`, or `.streamlit/secrets.toml`. They are excluded in `.gitignore`.
