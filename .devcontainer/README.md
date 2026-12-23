# OpenHealth eLMIS in Codespaces

The system installs and starts by itself. When it is ready, a browser tab opens on port 8000
(if not, open the **Ports** tab and click the globe icon next to port 8000).

Sign in with any demo user, password `openhealth`:

| User | Sees |
| --- | --- |
| `dispenser` | Dispensing queue, stock, AI forecast at North District Hospital |
| `clinician` | Patients, visits, prescriptions |
| `store` | District store stock and requisitions |
| `district` | All facilities, approvals, redistribution |
| `patient` | The patient's own appointments and medicines |
| `auditor` | Health chain verification and trace |

API documentation: add `/docs` to the address.

## Share the demo

The address is private to your GitHub account by default. To let others open it, in the **Ports** tab
right-click port 8000 and choose **Port Visibility > Public**, then copy the address.
Anyone with the link can then sign in with the demo users, so switch it back to Private after the demo.

## Useful commands (in the Terminal)

```bash
bash .devcontainer/start.sh                       # restart the system
tail -f /tmp/openhealth.log                       # see what the server is doing
cd backend && python -m app.seed --reset          # wipe and reload the demo data
cd backend && python -m pytest -q                 # run the tests
```

The codespace stops after 30 minutes without use and restarts the system when you reopen it.
Data entered during a demo is kept until you delete the codespace or reset the demo data.
