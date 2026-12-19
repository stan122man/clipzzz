# Your first clip in Clipzzz

[Download for Windows](https://github.com/stan122man/clipzzz/releases/latest/download/Clipzzz.Setup.exe) · [Check your PC](REQUIREMENTS.md) · [Back to Clipzzz](../README.md)

You only need **Clipzzz.Setup.exe**. The ZIPs on the download page are for developers. If you'd like to try the editor before connecting an AI model, start with **Caption a clip** and a short video of your own.

## Check the download

The installer is not signed with a Windows publisher certificate. Windows may show **Unknown publisher**. Check the file before opening it:

1. Get the EXE from the [official release](https://github.com/stan122man/clipzzz/releases/latest). Check that the address starts with `https://github.com/stan122man/clipzzz/`.
2. In your download folder, open PowerShell and run the command below. Use the actual filename if your browser renamed it.
3. Compare the **Hash** with the installer line in a trusted copy of `SHA256SUMS.txt` for the same version. If they differ or you're unsure about the source, don't run it.

```powershell
Get-FileHash -Algorithm SHA256 -LiteralPath '.\Clipzzz.Setup.exe'
```

Already using Clipzzz? [Back up your library and media](OPERATIONS.md#back-up-before-upgrading) before upgrading. Let any jobs finish and close the installed app first.

## 1. Set up a show

Run the installer and open **Clipzzz**. The welcome screen checks your PC. Connect a model for automatic clip selection and chat editing, or choose **Skip for now**. You can return to setup in **Settings**.

A **show** is a collection of episodes with a saved look. Give it a name, choose a starting template and click **Start clipping**. A podcast and a stand-up series can each have their own show.

## 2. Pick a starting point

### I have a YouTube link

1. Copy a public video or Short you own or have permission to download and edit. Choose **Paste a link** in Studio or **Import video → Paste a link**. You can also press **Ctrl+V** on the Studio workspace outside a text field. Nothing downloads until you confirm.
2. Choose **Clip full show** to find and edit standout moments across the whole video, **Find a moment** to ask Studio for a specific scene, **Auto reframe** for vertical video with captions, or **Caption a clip** for subtitles without recutting.
3. Check the show, template and model as applicable. Choose the import button for that workflow. The first YouTube import sets up the downloader automatically. Select **Run in background** to keep working or **Cancel import** to stop the download.
4. For **Find a moment**, wait for the transcript to appear in Studio, then ask for the scene you want. For **Clip full show**, look in **Recent clips** as the clips finish. Studio shows **Finding moments…** while the AI chooses clips, not the instructions it uses to do the work.

One public video at a time, not a playlist. Some other public video URLs work too. Private, removed, login-only or region-restricted videos may be unavailable. Use a local file if the host will not serve the video. [Where files go and how to troubleshoot](OPERATIONS.md#video-links)

### I want clips from a full episode

1. Click **Import video → Clip full show** and select the episode.
2. Check the show, **Brand template** and **Clipping agent**. Click **Start processing**.
3. Clipzzz transcribes the episode, finds moments and prepares cuts. The first transcription downloads a speech model, about 1.5 GB by default. Longer episodes take more time.
4. Open **Recent clips** to compare the results.

### I know the moment but not the timestamp

Open **Show folder** and copy the episode into it. Go back to Studio and tell your connected AI what to find. A description and a detail you remember are usually more useful than “find a good clip”.

> In the new episode, find the story about missing the flight. Include the question that sets it up. End after the punchline.

For a batch, try: “Find the five funniest moments under 30 seconds.” To let the episode determine the count, ask for every self-contained story instead.

### I already cut the video

Use **Import video → Caption a clip** to add subtitles, or **Import video → Auto reframe** to turn a finished widescreen clip into a captioned vertical one. You don't have to run the full-show workflow.

## 3. Check the cut

Select a clip, preview it and choose **Edit**. Watch the opening and ending first. Does the first sentence make sense without the previous minute? Does the clip finish the thought?

- **By hand:** trim on the timeline, correct names in the transcript, and check the framing when speakers change.
- **By chat:** open the AI editor over the timeline. Try “Keep the pause before the punchline but cut the silence after it.” Preview the change, then adjust it manually if you want.

## 4. Save the look and export

Open **Brand templates** to customise the layout, logo, fonts and caption colours. Save your preferred look for that show so you can reuse it on the next episode.

![Three example show styles: a full-frame launch, a stacked layout with a centre caption, and a bold yellow caption on a beach scene](images/show-templates.jpg)

Choose **9:16** for a vertical short. Preview the captions and crop, then select **Export**. Clipzzz renders an MP4 on your PC. The default output folder is `Videos\Clipzzz Clips` under your Windows profile. It doesn't post to social media.

## If you get stuck

| What you see | What to try |
| --- | --- |
| No automatic clips | Check that the correct show and AI model are selected. Adding a file to the folder alone isn't a clipping request. |
| First transcript takes a while | Check the internet connection, model download and free disk space. CPU transcription can take longer. |
| A name is misspelled | Fix the word in the transcript before exporting. |
| The wrong person is framed | Open the clip in **Edit** and adjust the crop for that shot. |
| A problem you can't resolve | Open **Report a problem**. Describe what you did and what you expected. Keep [private information](../SECURITY.md) out of public posts. |

[Storage and troubleshooting](OPERATIONS.md) · [Report a bug](https://github.com/stan122man/clipzzz/issues/new?template=bug_report.yml) · [Share an idea](https://github.com/stan122man/clipzzz/discussions/new?category=ideas)

## Demo image credits

The examples use fictional show names and an isolated demonstration project. The screenshots illustrate editing choices, not a guarantee of audience reach. The example clips and show library are not installed with Clipzzz.

- Launch and landing: [NASA / SpaceX, Kennedy Space Center](https://images.nasa.gov/details/KSC-20260830-MH-AJN01-0001-Roman_Space_Telescope_Isolated_Launch_and_Landing_Views-M26246).
- Earth: [West Coast of the Americas](https://svs.gsfc.nasa.gov/30180/) and [Aurora Australis](https://svs.gsfc.nasa.gov/30179/), Earth Science and Remote Sensing Unit, NASA Johnson Space Center; [4K Video from the ISS](https://svs.gsfc.nasa.gov/30771/), NASA Johnson.
- Clipzzz interface, crab and beach scene: Clipzzz project. Miniature filmstrip imagery: [U.S. Customs and Border Protection](https://commons.wikimedia.org/wiki/File:IFT5_Aerostat.webm).

The software licence does not grant rights to third-party footage. No affiliation or endorsement is implied.
