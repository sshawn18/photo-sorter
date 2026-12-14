# Photo Sorter

Sorts event photos and videos into one folder per family using face recognition.
**Everything runs on this PC.** No photo, video or face data is sent to any online service.

## Install - Windows (one click)
Download **`install.bat`** (or the same file from the CMS: Photo analysis -> Install on a new PC) and double-click it. It installs Git/Python if needed, downloads the app into `%USERPROFILE%\PhotoSorter`, adds a Desktop shortcut and starts it. Safe to run again. If Windows warns, choose *More info -> Run anyway*.

## Install - Windows (manual)
1. Install Git once: `winget install -e --id Git.Git` (or from git-scm.com).
2. Download the app:
   ```
   git clone https://github.com/sshawn18/photo-sorter.git
   ```
3. Open the `photo-sorter` folder and double-click **`start.bat`**. First run installs Python (if missing) and the libraries, which takes a few minutes. If it installed Python, close the window and double-click `start.bat` again.
4. A page opens in your browser at http://127.0.0.1:5757 (only your PC can open it).

## Install - Mac (macOS) - one line
Open **Terminal** (Cmd+Space, type "Terminal") and paste:
```
curl -fsSL https://raw.githubusercontent.com/sshawn18/photo-sorter/main/install.sh | bash
```
It downloads the app into `~/PhotoSorter`, puts a **Photo Sorter** launcher on your Desktop, and starts it. If Python 3.10+ is missing it opens the Python download page - install it, then paste the same line again. From then on, just double-click **Photo Sorter** on the Desktop. (If macOS blocks the launcher the first time: right-click it -> Open -> Open.)

## Install - Mac (macOS) - manual alternative
1. Open **Terminal** and download the app (this also offers to install Apple's command-line tools if you don't have Git):
   ```
   git clone https://github.com/sshawn18/photo-sorter.git
   ```
2. Install **Python 3.10 or newer** from https://www.python.org/downloads/macos/ (or `brew install python@3.12`).
3. Open the `photo-sorter` folder in Finder and double-click **`start.command`**.
   - If macOS says it can't be opened, right-click it -> **Open** -> **Open**.
   - If nothing happens when you double-click, run `chmod +x start.command` in Terminal once, or start it with `bash start.command`.
4. First run takes a few minutes. A page opens in your browser at http://127.0.0.1:5757.
5. The **Browse** buttons use the normal Finder folder dialog. If macOS asks whether Terminal may access files / Google Drive, choose **Allow**.
6. Google Drive on Mac: install *Drive for desktop*; your Drive appears in Finder under *Google Drive -> My Drive*. Choose folders there.

## Desktop shortcut (Windows)
Double-click **`create-shortcut.bat`** once. A **Photo Sorter** shortcut appears on your Desktop; from then on that is the one-click way to start the app. (Mac: the one-line installer already puts a launcher on your Desktop.)

## Updating
Nothing to do: every time you start the app (`start.bat` / `start.command`) it fetches the latest version first. Your children, face data and settings live in the `data` folder, which is never overwritten or uploaded.

## No Git?
On the GitHub page choose **Code -> Download ZIP**, unzip, and double-click `start.bat` (Windows) or `start.command` (Mac; if it won't open, run `bash start.command` in Terminal). (To update, download the new ZIP and copy your old `data` folder into it.)

## Use
1. **Children** - add each child (with their parents' consent): name (this is also the folder name), parent email, 2-3 clear face photos. Only face data (numbers) and a small face thumbnail are kept, never the reference photo.
2. **Sort an event** - pick the folder(s) of photos/videos and an output folder. Click **+ Add another folder** to include several folders in one run (the same works in *Group by face*); a photo reachable through two folders is counted once, and your last-used folders are remembered. Tip: use a folder inside *Google Drive for desktop* and the family folders sync to Drive.
   **Skip duplicate photos** (optional, in both *Sort an event* and *Group by face*): *Exact copies only* skips the same photo saved twice or resized; *Duplicates and near-identical shots* also skips burst shots taken a moment apart. The sharpest photo of each set is kept. Skipped photos are not sent to any family; they are copied to a `_Skipped duplicates` folder so you can check them. Videos are never skipped.
3. **Review** - photos the AI was unsure about. Tick the right families (or skip).
4. **Share** - in Google Drive, share each family folder with that family's email only. **Never share `_Review`, `_Unsorted` or `_Skipped duplicates`.**

Your originals are never changed - files are only copied.

## See and rearrange the results (Folders tab)
Click any photo to enlarge it (arrow keys to flip through, Esc to close). Tick photos (or Ctrl/Cmd+click), then drag them onto a folder on the left to move them (hold Ctrl/Option while dropping to copy), or use Copy / Cut / Paste (Ctrl/Cmd + C / X / V work too). *New folder* creates one. This changes the real files in the output folder, never your originals.

**Undo** (button in the toolbar, or Ctrl/Cmd + Z) reverses the last move, copy, new folder or folder rename, one step at a time (the last 50 steps are remembered, even after restarting). Undoing a copy removes only the copies this app made. If you've since moved or deleted those files by hand, it tells you nothing could be restored.

## Language
Use the English / 日本語 switch at the top right. The choice is remembered.

## No reference photos? Use "Group by face"
Pick the event folder and press *Find faces and group*. Photos of the same child are clustered into groups. Name each group once (name = folder name, parent email), or pick an already-known child. Then *Create family folders*.
- Same child split in two groups -> tick both, *Merge ticked*. Wrong face in a group -> click it to remove. Staff/strangers -> tick *Ignore* or leave unnamed.
- Named children are saved, so the next event can use the normal *Sort an event* with no naming.
- Tiny single faces (background strangers) are tucked under "Single faces".
- Face data for the grouping session is deleted as soon as you create the folders (or press Discard).
- Always glance at each group's thumbnails before naming: a mixed-up group would send photos to the wrong family.

## How it decides
- Confident match -> copied to that family's folder (a group photo goes to every family in it).
- Unsure -> `_Review` queue for a human. No face -> `_Unsorted/No face`. Faces but nobody known -> `_Unsorted/No match`.
- Videos: a frame every ~1.5 s (max 60). A family needs 2+ confident sightings so one bad frame can't misdeliver a clip.
- Settings tab: raise the thresholds for stricter matching (fewer wrong sends, more review).
- Very small or turned-away faces can't be matched - they end up in review/unsorted, never auto-sent.

## Privacy
- Server listens on 127.0.0.1 only and rejects requests from other websites.
- Data folder: `data/` (embeddings, face thumbnails, event records). Delete a child to remove their data, or use *Settings -> Delete ALL face data*.
- Parental consent and local privacy law (e.g. Japan's APPI) are the operator's responsibility.

## Licences of bundled models
YuNet face detector (MIT) and SFace recogniser (Apache-2.0), both from OpenCV Zoo - fine for business use and for sharing the tool.

## Daily sorting from the MAGMA CMS (recommended)

Open the CMS page **Photo sorting** on any staff PC and press **Sort photos**. Photo Sorter on that PC does the
work; nothing is typed or uploaded per PC.

**Once, by a CMS admin** (page *Photo sorting -> Google Drive*):
1. Google Cloud Console (free): new project -> enable **Google Drive API** -> *OAuth consent screen* (External,
   add yourself as test user, then **Publish app** so sign-in does not expire after 7 days) -> *Credentials* ->
   *OAuth client ID* -> type **Web application**. Add the redirect address shown on the CMS page exactly.
2. Paste client ID + secret on the page, press *Sign in to Google* (the account that owns the photos).
3. Paste the link of the Drive folder that holds the daily folders (names with the date, e.g. `20261205稲毛海浜公園`).

**Every day**: staff add photos to that day's folder, anyone presses *Sort photos*. For every booking that still has
no link (and stays that are on now) it finds the day folders by date, matches faces against the CMS reference photos,
**copies** the photos into `My Drive/Magma Photo Sorter/Guest folders/<children> <check-in date>`, and saves the share link on the
booking. Parents are skipped unless *Also include parents* is ticked. Anything unclear (no reference photo, several
folders for a date, unsure faces -> `Magma Photo Sorter/Needs review <day>`, families who declined photo use) is listed on the page and kept in
the run log; handle those by hand. Pressing again only processes new photos; two PCs never double-copy.

Google access is limited to: read photos, and manage only the folders this app creates (it cannot see-and-delete the rest of your Drive).

Face data stays on the PC. The CMS keeps the Google token encrypted; each PC only receives a one-hour pass.

## Older manual hand-off (optional)

Photos and face data never leave this PC. Only names come in, and Drive links go back.
In the CMS enable `SORTER_API_ENABLED=1` and create a Photo Sorter key under *AI agents*; paste address and key in
*Settings & privacy -> CMS connection*; use *Children -> Import guests*, then *Share -> Send links to the CMS*.
