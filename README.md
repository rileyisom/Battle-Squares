# Battle Squares ⚔️

A grid-based tactical combat game where tanks, boats, and planes battle for dominance!

**Tech stack:** Django, PostgreSQL, Tailwind CSS, vanilla JavaScript.

## One-time setup

You need Python 3.13, Node.js and PostgreSQL installed. On Windows, the PostgreSQL installer also
installs pgAdmin.

1. **Install dependencies**

   ```powershell
   python -m venv .venv
   .venv\Scripts\Activate.ps1        # macOS/Linux: source .venv/bin/activate
   pip install -r requirements.txt
   npm install
   ```

2. **Create the database.** In pgAdmin (or SQL Shell), create a login role named `battlesquares`
   with a password. Then create a database named `battlesquares` with that role as its **owner**.

3. **Configure `.env`.** Copy `.env.example` to `.env`, then fill in `SECRET_KEY` (any long random
   string) and `DB_PASSWORD`.

4. **Set up the app**

   ```powershell
   python manage.py migrate
   python manage.py createsuperuser
   ```

5. **Add a level.** Start the server (below), go to http://127.0.0.1:8000/admin/ and add a level
   under **Levels**. The map and enemies are generated automatically.

## Starting the server

```powershell
.venv\Scripts\Activate.ps1           # macOS/Linux: source .venv/bin/activate
python manage.py runserver
```

Open http://127.0.0.1:8000/ and log in with your superuser. Press **Ctrl+C** to stop the server.

If you forget a password, run `python manage.py changepassword <username>`.

## Tests

```powershell
python manage.py test
```

Tests use a temporary in-memory SQLite database, so they don't need any extra Postgres setup.

To run the browser checks, see `e2e/README.md`.
