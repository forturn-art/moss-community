# Moss Agent

**A trusted AI agent platform built for organizations.** · [简体中文](README.zh-CN.md)

Teams often have a small tool that everyone wants but only its author knows how to run. With Moss, a team can develop and test that tool in **Moss FDE**, offer a specific version for review through **Moss Marketplace**, and choose who can use it in **Moss Agent**. Staff can reach approved tools through their workspace and conversations. Software vendors can contribute individual capabilities this way, too.

## Try the first public code

Download [the source ZIP](https://github.com/forturn-art/moss-community/archive/refs/heads/main.zip), unzip it, open the extracted folder and run this with Python 3.11 or newer.

```sh
python3 examples/document-count/demo.py "Moss"
```

You should see **4**. Change the text and run it again. The [example plugin](examples/document-count/README.md) needs no packages, account or API key. The second public component is the [Marketplace browser client](components/install-state/README.md), which lets a storefront ask a connected host whether a particular plugin version is already installed.

These two components are open source under AGPL-3.0-or-later. The full Agent, FDE and Marketplace applications are still being prepared for public installation. Their release will identify the license for each component.

## Where we're heading

Suppose requests keep coming back because one attachment is missing. One team knows the rule and another keeps discovering it the hard way. We'd like teams to be able to save the verified rule and its exceptions, turn it into a tested reminder, and share that reminder across the organization. Building that path from shared memory to collective skills is our long-term goal.

Which tool in your organization would you want other teams to use? [Join the discussion](https://github.com/forturn-art/moss-community/discussions) or [report a problem with the example](https://github.com/forturn-art/moss-community/issues).

Maintained by ben huang.
