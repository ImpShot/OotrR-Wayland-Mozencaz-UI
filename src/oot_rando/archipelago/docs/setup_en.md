# Setup Guide for Ocarina of Time Remake Archipelago

## Required Software
 - [OOTRandomizer](https://github.com/Mozencaz/OotrR/releases/latest) by Mozencaz
 - A Nintendo Switch 2 Emulator of your choice OR an OOT recompilation like [Longshot](https://longshot.magicbean.dev/)

 ## Create a Config (.yaml) File

### What is a config file and why do I need one?

See the guide on setting up a basic YAML at the Archipelago setup
guide: [Basic Multiworld Setup Guide](/tutorial/Archipelago/setup/en)

### Where do I get a config file?

The Player Options page on the website allows you to configure your personal options and export a config file from
them. Player options page: [Ocarina of Time Remake Player Options Page](/games/OoT%20Remake/player-options)

Alternatively, you can export a config file from the OOTRandomizer application.

### Verifying your config file

If you would like to validate your config file to make sure it works, you may do so on the YAML Validator page. YAML
validator page: [YAML Validation page](/mysterycheck)

### Building the APWorld for your host

In OOTRandomizer, export the APWorld from Settings, or run
`python -m oot_rando apworld GAME.nup`. Give the resulting `oot_remake.apworld`
to whoever runs the multiworld, so they can put it in Archipelago's
`custom_worlds` folder. Use an APWorld exported by the same OOTRandomizer
version that players use to apply their patches. Rebuild the APWorld and
regenerate the multiworld if it was generated with NPC souls before those
souls were included in the exported catalog.

Archipelago handles item placement and accessibility. OOTRandomizer's solo
placement difficulty, fake item traps, and Rupee Mania are not APWorld options.
Turning off chests requires enough other location types to place progression.
When using all enemy souls, the broad matching mode (scene) gives the logic
more progression locations than strict matching.

The remake has 98 obtainable Gold Skulltula Tokens under this logic, so a
token goal for the Rainbow Bridge or Ganon's Boss Key can ask for up to 98.
If you reuse an older YAML with 99 or 100 as an active goal, lower the count
or export a new YAML. Inactive count fields in older YAMLs can be left alone.

## Joining a Multiworld Game

### Obtain your patch file

When you join a multiworld game, you will be asked to provide your YAML file to whoever is hosting. Once that is done,
the host will provide you with either a link to download your data file, or with a zip file containing everyone's data
files. Your data file should have a `.aprmk` extension.

Launch the OOTRandomizer application. In the Multiworld section, Choose your `.aprmk` file and allow the randomizer to complete patching. Then connect to the Archipelago server with your slot.