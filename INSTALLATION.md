# Native installation · 0.9.3

For the shortest install on Windows and Linux follow [Docker quick install](README.md). Use this page for a separate Python instance. Use only one server per database.

## Linux

Install Python 3.12 with venv support. Start in the extracted studio directory. Use a fresh instance folder. Commands assume a POSIX shell.

~~~sh
python3.12 -m venv ../runtime
../runtime/bin/python -m pip install --upgrade pip==26.3.1
../runtime/bin/python -m pip install -c docs/verified-constraints.txt .
../runtime/bin/python -m pip check
mkdir ../instance
cp -R alembic alembic.ini ../instance/
umask 077
../runtime/bin/python -c "import pathlib,secrets; open('../instance/.env','x').write(pathlib.Path('.env.example').read_text().replace('replace-with-a-long-random-secret-before-use',secrets.token_hex(32)))"
cd ../instance
../runtime/bin/python -I -m alembic upgrade head
../runtime/bin/rtrs bootstrap-admin --username admin
../runtime/bin/python -I -m uvicorn app.main:app --host 127.0.0.1 --port 8000
~~~

Visit http://127.0.0.1:8000/login. Stop with Ctrl+C. On later starts run the last command from the instance folder. For account setup the PowerShell example below also works with PowerShell 7 on Unix from a separate terminal.

## Windows


Use an isolated local directory. Install CPython 3.12 and uv. Open PowerShell in an empty parent folder containing the ZIP, and run the following commands. Internet access is needed for the build backend and Python packages.

    Expand-Archive -LiteralPath .\Studio-0.9.3-Submission.zip -DestinationPath .\unpacked
    uv venv --python 3.12 .\runtime
    uv build --no-cache --wheel --python .\runtime\Scripts\python.exe --out-dir .\dist .\unpacked\studio
    uv pip install --no-cache --python .\runtime\Scripts\python.exe -c .\unpacked\studio\docs\verified-constraints.txt .\dist\reasoning_trace_review_studio-0.9.3-py3-none-any.whl
    New-Item -ItemType Directory instance
    Copy-Item .\unpacked\studio\alembic .\instance -Recurse
    Copy-Item .\unpacked\studio\alembic.ini .\instance
    Copy-Item .\unpacked\studio\.env.example .\instance\.env
    Set-Location instance

Run the next command once for a **new** installation. It replaces the placeholder in the new file. Keep the file private and preserve it across restarts.

    ..\runtime\Scripts\python.exe -I -c "import pathlib,secrets; p=pathlib.Path('.env'); p.write_text(p.read_text().replace('replace-with-a-long-random-secret-before-use', secrets.token_hex(32)), encoding='utf-8')"

Run all administrative and startup commands from the instance folder. Existing environment variables take precedence over .env. Leave the development server on loopback.

    ..\runtime\Scripts\python.exe -I -m alembic upgrade head
    ..\runtime\Scripts\rtrs.exe bootstrap-admin --username admin
    ..\runtime\Scripts\python.exe -I -m uvicorn app.main:app --host 127.0.0.1 --port 8000

Sign in at http://127.0.0.1:8000/login. Check /health/live and /health/ready. Use Import to load the supplied example problems before their traces. The examples contain no human labels. For user provisioning use the authenticated administrator API described below. Stop with Ctrl+C. On subsequent starts use only the last command.

## Add a reviewer

There is no user creation form. From a separate PowerShell window, use the following local API example for a new account. Enter the administrator credentials first, then the new account credentials. Set the role to annotator or adjudicator. Use individual accounts and passwords of at least 12 characters. Use a separate adjudicator for a disputed pair.

    $base = 'http://127.0.0.1:8000'
    Invoke-WebRequest "$base/login" -SessionVariable studio -UseBasicParsing | Out-Null
    $admin = Get-Credential -Message 'Administrator credentials'
    $body = @{username=$admin.UserName; password=$admin.GetNetworkCredential().Password} | ConvertTo-Json
    $headers = @{'X-CSRF-Token'=$studio.Cookies.GetCookies([uri]$base)['rtrs_csrf'].Value}
    Invoke-RestMethod "$base/api/v1/auth/login" -Method Post -WebSession $studio -Headers $headers -ContentType application/json -Body $body | Out-Null
    $headers['X-CSRF-Token'] = $studio.Cookies.GetCookies([uri]$base)['rtrs_csrf'].Value
    $account = Get-Credential -Message 'New reviewer credentials'
    $body = @{username=$account.UserName; password=$account.GetNetworkCredential().Password; role='annotator'} | ConvertTo-Json
    Invoke-RestMethod "$base/api/v1/users" -Method Post -WebSession $studio -Headers $headers -ContentType application/json -Body $body
    Invoke-RestMethod "$base/api/v1/auth/logout" -Method Post -WebSession $studio -Headers $headers
    Remove-Variable body,admin,account,headers,studio

Open Assign reviews as administrator. Choose distinct accounts for each revision. Reviewers use Annotation queue. The adjudicator uses Agreement. Keep exported datasets private because IDs, labels, reference answers and notes are included.

## Existing 0.9.1 and 0.9.2 installations

Stop writers, make and verify a separate backup using docs/OPERATIONS.md, and keep the previous environment and .env. Install the new package into a fresh environment. Point the instance to the existing database and use alembic upgrade head. This patch adds no database revisions or dataset format changes. Do not bootstrap an existing account database. Rerun the checker where updated evidence matters. Earlier runs are preserved.
