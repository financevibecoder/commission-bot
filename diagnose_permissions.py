import os
from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

# Configuration - Match your app.py
SERVICE_ACCOUNT_FILE = r"C:\Users\ArtyAkhtenberg\OneDrive - Brex Inc\Documents\commission-bot\service_account.json"
SCOPES = [
    "https://www.googleapis.com/auth/documents.readonly",
    "https://www.googleapis.com/auth/drive.readonly"
]

# Updated with the provided Doc ID
TEST_DOC_ID = "1ZoL_XGuBPghJlr1OwGHw19irPP_7h8QjUocgDmqoEqU" 

def diagnose():
    try:
        if not os.path.exists(SERVICE_ACCOUNT_FILE):
            print(f"❌ Error: Service account file not found at {SERVICE_ACCOUNT_FILE}")
            return

        creds = service_account.Credentials.from_service_account_file(
            SERVICE_ACCOUNT_FILE, scopes=SCOPES
        )

        print(f"Service Account Email: {creds.service_account_email}")
        print("-" * 30)
        
        # 1. Test Drive API (Can I see the file?)
        print("Testing Drive API...")
        try:
            drive_service = build("drive", "v3", credentials=creds)
            file_metadata = drive_service.files().get(fileId=TEST_DOC_ID, fields="name, owners").execute()
            print(f"✅ Drive API Success: Found file '{file_metadata.get('name')}'")
        except HttpError as e:
            print(f"❌ Drive API Failure: {e}")
            if e.resp.status == 403:
                print("\n💡 Diagnosis: The service account is being blocked from seeing this file.")
                print("1. Go to the Google Doc in your browser.")
                print(f"2. Click 'Share' and add: {creds.service_account_email}")
                print("3. Ensure it is added as 'Viewer'.")

        print("-" * 30)

        # 2. Test Docs API (Can I read the content?)
        print("Testing Docs API...")
        try:
            docs_service = build("docs", "v1", credentials=creds)
            doc = docs_service.documents().get(documentId=TEST_DOC_ID).execute()
            print(f"✅ Docs API Success: Read contents of '{doc.get('title')}'")
        except HttpError as e:
            print(f"❌ Docs API Failure: {e}")
            if e.resp.status == 403:
                print("\n💡 Diagnosis: The Drive API worked, but the Docs API failed.")
                print("1. Go to: https://console.cloud.google.com/apis/library/docs.googleapis.com")
                print("2. Make sure it is ENABLED for the project 'commissions-faq-chatbot'.")

    except Exception as e:
        print(f"❌ An unexpected error occurred: {e}")

if __name__ == "__main__":
    diagnose()