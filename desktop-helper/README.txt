RDX AI MedNotes Desktop Helper
=====================

Use this helper to hold Shift + Z and dictate while another application is in front. You do not need it to dictate while using the RDX AI MedNotes browser page itself.

1. Extract the entire ZIP on the same computer where you want to dictate. Keep the files together in their folder.
2. Install Python 3, including tkinter. On Windows, also install the Python launcher (py). The computer must have internet access for the initial package installation.
3. Mac: open Start-Mac.command. Windows: open Start-Windows.bat. The first launch installs the microphone and keyboard packages. You may need to grant microphone and keyboard monitoring permissions. Keep the helper window open.
4. In the RDX AI MedNotes web page, sign in, open the intended note, expand Global shortcut, and click Pair desktop helper.
5. Copy the pairing code from the page, paste it into the helper and click Connect. Keep the browser tab open on that note. The code is private: do not share it.
6. Hold Shift + Z, dictate, and release either key. The text will be added to the note in the browser. Click Save note to save it.

Mac security may ask you to confirm opening a downloaded script. If the launcher is not executable after extraction, open Terminal in the extracted folder and run:
    chmod +x Start-Mac.command
    ./Start-Mac.command

If sending fails, the helper retains the recording in memory for Retry. Closing the helper discards it. The shortcut may type a capital Z in the app that has focus. Reconnect after refreshing the paired page or restarting the server.

Install with Codex or another coding assistant
===============================================

After extracting this ZIP, open a coding assistant that can access your computer and copy the prompt below into it. If it cannot see the extracted folder, tell it the folder's location. A text-only chatbot cannot install software by itself.

--- Copy from here ---
Help me install and launch the RDX AI MedNotes Desktop Helper from this extracted folder on my computer. First read README.txt and inspect the launcher and requirements files. Identify whether I am using macOS or Windows and find the extracted helper folder. Check that a compatible Python 3 installation with tkinter is available and help me install any missing prerequisite. Set up and use a virtual environment inside the helper folder, install the packages from requirements.txt, and launch the helper using the appropriate Mac or Windows launcher. Diagnose any errors and explain any operating-system permissions I need to enable for microphone or global keyboard access. Do not ask me to share my RDX AI MedNotes password or pairing code. Once the helper opens, tell me how to pair it with my own signed-in RDX AI MedNotes browser tab. Ask me before making system-wide changes or installing system-wide software.
--- End of prompt ---

Enter the pairing code directly into the helper yourself. Do not paste it into the coding assistant or share it with anyone.
