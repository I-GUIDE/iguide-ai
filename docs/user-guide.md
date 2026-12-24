# Using the I-GUIDE agent

You ask in your own words. The agent searches the I-GUIDE catalogue, works with your files, computes, draws maps, and says what it used. It can make mistakes, so check what matters.

What you see depends on your deployment and your account. A part of this guide that you do not find on your page is not open to you there. Where you can ask for it, the page says so with **Ask for it**.

- [The page](#the-page)
- [Files](#files)
- [Notebooks](#notebooks)
- [The Tools tab](#the-tools-tab)
- [Skills](#skills)
- [Making a tool of your own: create mode](#making-a-tool-of-your-own-create-mode)
- [Rules](#rules)
- [Sharing](#sharing)
- [When something does not work](#when-something-does-not-work)

## The page

The chat is in the middle. Maps, notebooks and other results open beside it, each in a tab. The button at the left of the top bar shows the side panel, which has three parts:

- **Chats**: your earlier conversations. Open one to go on with it.
- **Tools**: what the agent can use for you.
- **Workflows**: worked examples that you can run step by step.

While the agent works you see each step. The square button stops it. You can close the page or reload it: the agent goes on, and the answer is there when you come back. The bell beside the message box tells you when an answer is ready.

To change something you asked earlier, use the pencil beside that message (**Edit this message**). Sending it replaces that message and everything after it.

Sometimes the agent asks you before it does something. It shows exactly what would run. Nothing of it happens until you answer.

## Files

Attach files with the paper clip, or drop them on the chat. GeoJSON, shapefiles as a zip, CSV, GeoTIFF, Excel files and notebooks all work. The agent keeps them for the whole conversation, so you attach a file once.

What the agent makes for you is a download under its answer. Your files stay until you delete them. To make room, delete a conversation and tick **and its files**.

## Notebooks

Attach a `.ipynb` file, or ask for one: "Make a notebook that plots the population of these counties." It opens beside the chat, and you see the agent write and run its cells.

| To do this | Do that |
|---|---|
| Run a cell | The arrow beside it |
| Run everything from the top | **Run all**. It restarts the kernel first |
| Change a cell | Double-click it, then **Save** or Ctrl+Enter (⌘+Enter on a Mac) |
| Add a cell | Point between two cells, then **+ Code** or **+ Markdown** |
| Move, copy or delete a cell | Right-click it |
| Ask about a cell | Click it, or shift-click for several, and write in the chat. **Clear** ends the selection |
| Stop a cell that takes too long | **Interrupt the running cell** |
| Take the notebook with you | **Download the notebook with its outputs** |

Good to know:

- **Variables live in the kernel, and the kernel ends.** The kernel starts when you open the notebook, and the label at the top says whether it is busy. It ends after half an hour without use, or when you start more notebooks than you may have running, which is two in most deployments. The cells and their outputs stay. Run the notebook again to have the variables back.
- **Your changes are kept** with the conversation's files, and go when you delete those. The file that you attached is not changed.
- **Code has no internet access.** Ask the agent to get the data first; it can load data from the platform and from a list of public sources. Packages are installed for you when a cell imports them or has a `%pip install` line.
- **A cell stops** when it prints more than 20 MB. Print a summary and write the data to a file.

## The Tools tab

**Installed** lists what the agent uses in your conversations:

- **Your skills and tools**: what you made or installed.
- **Built-in tools**: what this deployment has. Switch one off, and the agent works without it in your conversations, from your next message. Nobody else notices.
- **Always on**: the deployment's guards and checks, which run for everybody.

**Settings** on a row says what it can do, when it is used and where it runs.

**Market**, where there is one, lists what administrators and other people offer. **Read it** shows you all of an item before you install it. **Install** adds it for you alone, in the version you installed. When there is a newer one, the row says so, and nothing changes until you press **Update**.

## Skills

A skill is a written procedure that the agent reads when a task calls for it: the steps your group follows for a flood map, say, or how your reports are laid out. It needs no programming.

1. Open Tools, then **Add a skill**.
2. Paste the text, upload the folder as a zip, or take one from a public GitHub repository with **From GitHub**.
3. Press **Add**. If something is missing, the page says what.

A skill is a file called `SKILL.md`:

```markdown
---
name: county-flood-report
description: Use when the user asks for a flood report of a county.
---

1. Get the county's boundary and its elevation.
2. Compute the area below the level the user names.
3. Report it in square kilometres, with the source of the elevation.
```

The agent decides by the description whether to read the rest, so say there when to use the skill. If it does not use yours, name it in your question.

You can also have one written. After a conversation that went well, switch on create mode and ask: "Save the steps that worked here as a skill."

## Making a tool of your own: create mode

A tool does one computation the same way each time. You describe it, and the agent writes it.

1. Press the puzzle piece beside the message box (**Create mode**).
2. Say what the tool takes and what it returns, and **give an example whose right answer you know**. The agent turns it into a test, and the test is what tells you later that the tool is right.
3. The agent writes the tool, tests it, and leaves it in the Tools tab as a draft. Nothing it wrote is used yet.
4. Open **Read it** and look at the code and the tests. Press **Install** to use it.
5. Leave create mode and ask for something that needs the tool.

The label on the row says what the tests showed:

| Label | What it means |
|---|---|
| **reproduces its source** | A test gives a number that the paper or repository it was made from reports |
| **passes its tests** | The tests compare results with values that somebody gave. They are as good as those values |
| **runs; checks no value** | It ran, and nobody checked a number |
| **not tested: a view** | It is a page to look at. Open it to see whether it works |

To change a tool, switch on create mode again and name it: "Add a unit option to my `buffer-count` tool." You get a new version, and yours stays as it is until you press **Update**.

A tool runs in a closed container, without internet access and without your other files. What it needs, you give it as a file.

## Rules

A rule asks you before a tool runs, refuses it, or checks the answer. Under Tools, **Add a rule**: choose **Before a tool runs** or **Check the answer**, name the tool, and write what you want to be asked or told. For example: ask me before `embed_zones`.

Rules only restrict. None of them can allow something that the deployment does not.

## Sharing

Where sharing is open, the row of your skill or tool has two ways:

- **Copy link**: whoever has the link can read and install it. **Revoke link** ends that, also for those who installed it.
- **Ask to list**: a moderator reads it, and after they approve it everyone finds it in the Market. A newer version of yours is read again before others get it.

**Report** tells the moderators that something is wrong with somebody's item. They see your reason and not your name.

## When something does not work

| What you see | What to do |
|---|---|
| The agent says that the day's limit is reached | It opens again the next day. An administrator can raise it |
| Your question waits for a place | Others are being answered, or three questions of yours are. It starts by itself |
| "The agent is being updated" | The page sends your question again by itself |
| The agent does not use a tool that you expect | Look whether it is switched on under Tools, and name it in your question |
| The answer is wrong or left something out | Say what is wrong. The agent still has its files and results, and need not start again |
| A cell says that a name is not defined | The kernel is new. Use **Run all** |
