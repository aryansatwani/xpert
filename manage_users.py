"""Admin tool for accounts.

  python manage_users.py list
  python manage_users.py reset-password someone@example.com     (prompts for the new password)
  python manage_users.py delete someone@example.com

The invite list itself is the ALLOWED_EMAILS environment variable (comma-separated), or the default
list in fpl/auth.py if it isn't set.
"""
import getpass
import sys

from fpl import auth

if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "list"
    if cmd == "list":
        users = auth.list_users()
        print("Invite list:", ", ".join(sorted(auth.allowed_emails())))
        print("Registered:", users or "nobody yet")
    elif cmd == "reset-password" and len(sys.argv) == 3:
        pw = getpass.getpass("New password (8+ characters): ")
        if len(pw) < 8:
            sys.exit("Too short.")
        print("Done." if auth.set_password(sys.argv[2], pw) else "No such account.")
    elif cmd == "delete" and len(sys.argv) == 3:
        print("Deleted — they can set up again." if auth.delete_user(sys.argv[2]) else "No such account.")
    else:
        print(__doc__)
