# Gulaman Orders: setup on your Windows PC

About 20 minutes, done once. Your PC runs the app. Your phone opens it from anywhere
(home Wi-Fi, mobile data, anywhere) through **Tailscale**, a private network that only
your own devices can join. Nobody else on the internet can see the app.

## 1. Install Python
1. Go to https://www.python.org/downloads/ and click the big **Download Python** button.
2. Run it. Keep the default options and click **Install Now**.

## 2. Install Tailscale on the PC
1. Go to https://tailscale.com/download, download for **Windows**, install.
2. Click the Tailscale icon near the clock, then **Log in**. Use the Google or Microsoft
   account you'll also use on your phone.
3. In your browser, open https://login.tailscale.com/admin/dns and:
   - make sure **MagicDNS** is on
   - under **HTTPS Certificates**, click **Enable HTTPS**

## 3. Install the app
1. Right-click the zip you were sent, choose **Extract All…**, change the folder to **`C:\`**
   (just that), and click **Extract**. You should now have a folder **`C:\Gulaman`**.
   Don't put it on the Desktop or in Documents, which OneDrive may sync.
2. Open `C:\Gulaman\windows` and double-click **`setup-windows.bat`**.
   If Windows says "Windows protected your PC", click **More info**, then **Run anyway**.
3. When asked, type two passwords (at least 10 characters each). Nothing shows while you type;
   that's normal.
   - **Admin**: yours. It can add, edit and delete orders.
   - **Viewer**: for helpers. It can only look.
4. At the end it shows an address like `https://your-pc.tail1234.ts.net`. Write it down.

## 4. Your phone
1. Install **Tailscale** from the App Store / Play Store and log in with the **same account**.
   Leave it turned on.
2. Open the address from step 3.4 in your phone's browser and log in as `admin`.
3. Add it to your home screen: Share, then **Add to Home Screen** (iPhone), or the ⋮ menu,
   then **Add to Home screen** (Android).

## Keep in mind
- **The PC must stay on and logged in.** The app starts by itself when you log in. Setup
  already stopped the PC from sleeping while plugged in. After Windows restarts for updates,
  log in again.
- **Backups**: each day the orders are copied to `C:\Users\<you>\Backups\gulaman\`
  (the last 30 days are kept). Now and then, copy that folder to a USB stick or Google Drive.
- **Stop / start the app**: `C:\Gulaman\windows\stop-gulaman.bat` / `start-gulaman.bat`.
- **Change passwords**: stop the app, open Command Prompt and run
  `cd C:\Gulaman` then `.venv\Scripts\python.exe serve.py --setup`, then start the app again.
- **Updating to a new version**: stop the app, replace the files in `C:\Gulaman` with the new zip,
  run `setup-windows.bat` again. Your orders and passwords are stored elsewhere
  (`%APPDATA%\gulaman`) and are not touched.

## If something's wrong
- Phone says the site can't be reached: is Tailscale on (on the phone *and* the PC)? Is the PC on?
- Send a photo of the error, plus the file `%APPDATA%\gulaman\gulaman.log`
  (paste `%APPDATA%\gulaman` into the File Explorer address bar to find it).
