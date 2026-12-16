# Deploy Jarvis on Oracle Cloud's free server

Jarvis runs on an Oracle Cloud "Always Free" Ampere (ARM) server in Docker, with Caddy in
front for HTTPS. The address is `https://<your-ip-with-dashes>.sslip.io`: sslip.io turns
any IP into a hostname, so no domain is needed, and Caddy gets a free Let's Encrypt
certificate for it. It runs with your PC off.

You do steps 1–3 in Oracle's console (about 15 minutes). Step 4 is one command on your PC.

## 1. Create the Oracle account

Sign up at <https://www.oracle.com/cloud/free/>. A card is needed for identity checks; the
Always Free resources are not charged.

- **Home region**: choose it carefully, because it can't be changed later and the free ARM
  servers only run there. Pick one near you (in India: Mumbai or Hyderabad).

## 2. Create the server

Console → **Compute → Instances → Create instance**:

| Setting | Value |
|---|---|
| Name | `jarvis` |
| Image | **Change image → Ubuntu → Canonical Ubuntu 24.04** |
| Shape | **Change shape → Ampere → VM.Standard.A1.Flex**, 2 OCPUs, 12 GB memory (marked "Always Free-eligible") |
| Networking | Keep the defaults: a new virtual cloud network with a public subnet, and **Assign a public IPv4 address** on |
| SSH keys | **Generate a key pair for me → Save private key**. Save it as `C:\Users\RIDDHIMAN\.ssh\oracle-jarvis.key` |
| Boot volume | Default |

Select **Create**. When it shows **Running**, copy its **Public IP address**.

**"Out of capacity"?** The free ARM servers are popular. Try another availability domain
(the AD-1/2/3 choice under Placement), try 1 OCPU and 6 GB, or try again later. The free AMD
shape (`VM.Standard.E2.1.Micro`, 1 GB) also works; the setup script adds swap for it, but
it is slow.

## 3. Open ports 80 and 443 in Oracle's network

Oracle blocks web traffic at the network level until you allow it. On the instance page
open the **subnet** (under Primary VNIC), then **Security → Default Security List → Add
Ingress Rules**:

- Source CIDR `0.0.0.0/0`, IP protocol **TCP**, destination port range `80,443`

Leave the existing port 22 (SSH) rule as it is. The server's own firewall is opened by the
setup script.

## 4. Deploy from your PC

In PowerShell, from the Jarvis folder:

```powershell
.\deploy\oracle\deploy.ps1 -Ip <public IP>
```

If you saved the key elsewhere, add `-Key <path to the key>`. If Windows refuses to run the
script, run `Set-ExecutionPolicy -Scope Process Bypass` first.

The script:
1. packs the code (no `node_modules`, no build output, no local database);
2. uploads it and your `.env` (OpenAI and Firebase settings) to the server, readable only by
   your server user;
3. on the server: installs Docker, opens ports 80 and 443 in the server firewall, builds
   the image, and starts Jarvis and Caddy. The first run takes about 10 minutes.

It ends by printing the live address and the Vapi Custom LLM URL.

## 5. Finish

1. **Firebase**: console → Authentication → Settings → **Authorized domains → Add domain**:
   `<ip-with-dashes>.sslip.io`. Without it, sign-in on the new address fails.
2. Open `https://<ip-with-dashes>.sslip.io/app` and sign in. Your local data is not copied:
   the server starts with an empty database.
3. In the **Phone line** tab, create the line key and follow its Vapi steps. The URL it
   shows is now the right one.

## Updating, logs, backups

- **Deploy changes**: run `deploy.ps1` again. The database is kept.
- **Logs**:
  `ssh -i $HOME\.ssh\oracle-jarvis.key ubuntu@<ip> "cd ~/jarvis/deploy/oracle && sudo docker compose logs --tail 100 jarvis"`
- **Back up the database** (stops Jarvis for a few seconds), on the server:
  ```bash
  cd ~/jarvis/deploy/oracle && mkdir -p ~/backups
  sudo docker compose stop jarvis
  sudo docker run --rm -v jarvis_jarvis-data:/data -v ~/backups:/b alpine cp /data/jarvis.db /b/jarvis-$(date +%F).db
  sudo docker compose start jarvis
  ```
  Copy it to your PC with `scp -i $HOME\.ssh\oracle-jarvis.key ubuntu@<ip>:backups/* .`

## Things to know

- **Idle reclaim.** Oracle may stop Always Free servers that look idle over 7 days (very low
  CPU, network and, on ARM, memory use). Jarvis is idle most of the time, so this can
  happen. Converting the account to **Pay As You Go** is the usual way to avoid it; the
  Always Free resources stay free, but anything beyond them is billed, so set a budget
  alert. Check Oracle's current terms first.
- **The address follows the IP.** If the server's public IP ever changes, run `deploy.ps1`
  with the new IP, then update the Firebase authorized domain and the URL in Vapi.
- **Production mode.** The app refuses to start without `OPENAI_API_KEY` and the Firebase
  service account settings; `deploy.ps1` shows the log when that happens.
- **Security.** Only ports 22, 80 and 443 are open. SSH accepts only your key. The app
  container runs as a non-root user on a read-only file system.

## Files

- `deploy/oracle/deploy.ps1`: run on your PC.
- `deploy/oracle/server-setup.sh`: run on the server by `deploy.ps1`; safe to run again.
- `deploy/oracle/docker-compose.yml`, `deploy/oracle/Caddyfile`: Jarvis plus Caddy (HTTPS).
