<picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/banner-dark.svg">
    <img alt="Family history, visualized. Interactive charts and tools for webtrees." src="assets/banner-light.svg" width="100%">
</picture>

I build open-source tools for **family history research**. The main ones are interactive
chart modules for [webtrees](https://www.webtrees.net), the free web-based genealogy
application. Around them sit the libraries and tools that support them.

The chart modules draw plain SVG with [D3.js](https://d3js.org) in the browser. The fan chart
zooms and exports, and the pedigree and descendants charts reach many generations.

The site **[magicsunday.github.io](https://magicsunday.github.io/)** gives an overview of the projects
with a short description each, and shows the activity of the account as live charts.

<br>

## Charts for webtrees

<table>
    <tr>
        <td width="33%" align="center" valign="middle">
            <a href="https://github.com/magicsunday/webtrees-fan-chart">
                <img alt="Ancestor fan chart of a family tree" src="assets/webtrees-fan.png" width="100%">
            </a>
        </td>
        <td width="33%" align="center" valign="middle">
            <a href="https://github.com/magicsunday/webtrees-pedigree-chart">
                <img alt="Pedigree chart of a family tree" src="assets/webtrees-pedigree.png" width="100%">
            </a>
        </td>
        <td width="33%" align="center" valign="middle">
            <a href="https://github.com/magicsunday/webtrees-descendants-chart">
                <img alt="Descendants chart of a family tree" src="assets/webtrees-descendants.png" width="100%">
            </a>
        </td>
    </tr>
    <tr>
        <td valign="top"><h3><a href="https://github.com/magicsunday/webtrees-fan-chart">Fan chart</a></h3></td>
        <td valign="top"><h3><a href="https://github.com/magicsunday/webtrees-pedigree-chart">Pedigree chart</a></h3></td>
        <td valign="top"><h3><a href="https://github.com/magicsunday/webtrees-descendants-chart">Descendants chart</a></h3></td>
    </tr>
    <tr>
        <td valign="top">Ancestors as concentric rings. Zoom, export and color the family branches.</td>
        <td valign="top">The classic ancestor tree in several layouts, from a handful to very many generations.</td>
        <td valign="top">Everyone who came after a person, with spouses shown next to each branch.</td>
    </tr>
</table>

### Statistics dashboard

<a href="https://github.com/magicsunday/webtrees-statistics">
    <img alt="Statistics dashboard with headline figures and charts" src="assets/webtrees-statistics.png" width="100%">
</a>

**[Statistics](https://github.com/magicsunday/webtrees-statistics)** turns a family tree into a dashboard.
Names, life spans, families, places and the health of the data each get their own tab, with donut, sankey,
population pyramid and world map charts.

### Install

Install with Composer into an existing webtrees site. The README of each module has the details.

```sh
composer require magicsunday/webtrees-fan-chart --with-dependencies --update-no-dev
composer require magicsunday/webtrees-pedigree-chart --with-dependencies --update-no-dev
composer require magicsunday/webtrees-descendants-chart --with-dependencies --update-no-dev
composer require magicsunday/webtrees-statistics --update-no-dev
```

<br>

## Around the charts

| Project | What it does |
| --- | --- |
| [webtrees-docker](https://github.com/magicsunday/webtrees-docker) | Self-host webtrees with one command. A wizard generates the Docker stack. |
| [webtrees-obituary-matcher](https://github.com/magicsunday/webtrees-obituary-matcher) | Suggests missing death dates by scoring people against public obituary notices, with an explanation for every match. |
| [webtrees-chart-lib](https://github.com/magicsunday/webtrees-chart-lib) | The shared D3 chart library behind the modules, with many chart types. |
| [webtrees-module-base](https://github.com/magicsunday/webtrees-module-base) | Shared PHP base classes for date, name, image and place handling. |
| [webtrees-module-installer-plugin](https://github.com/magicsunday/webtrees-module-installer-plugin) | Composer plugin that places webtrees modules where they belong. |

## Libraries and tools

| Project | What it does |
| --- | --- |
| [gedcom-parser](https://github.com/magicsunday/gedcom-parser) | Streaming GEDCOM 5.5.1 and 7.0 parser with a fully typed model. |
| [imagemeta](https://github.com/magicsunday/imagemeta) | Read-only EXIF, XMP, IPTC and QuickTime metadata for photos and videos. |
| [photo-renamer](https://github.com/magicsunday/photo-renamer) | Renames and deduplicates photos by metadata and perceptual hash. |
| [jsonmapper](https://github.com/magicsunday/jsonmapper) | Maps JSON to typed PHP objects. |
| [xmlmapper](https://github.com/magicsunday/xmlmapper) | Maps PHP objects to XML. |
| [typo3-migration-analyzer](https://github.com/magicsunday/typo3-migration-analyzer) | Generates missing TYPO3 Extension Scanner matcher configs. |

<br>

## Activity

<picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/activity-heatmap-dark.svg">
    <img alt="Contribution calendar of the last year" src="assets/activity-heatmap-light.svg" width="100%">
</picture>

<br><br>

<picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/activity-monthly-dark.svg">
    <img alt="Contributions per month" src="assets/activity-monthly-light.svg" width="100%">
</picture>

<br><br>

<table>
    <tr>
        <td width="50%" valign="top">
            <picture>
                <source media="(prefers-color-scheme: dark)" srcset="assets/activity-languages-dark.svg">
                <img alt="Languages by share of code" src="assets/activity-languages-light.svg" width="100%">
            </picture>
        </td>
        <td width="50%" valign="top">
            <picture>
                <source media="(prefers-color-scheme: dark)" srcset="assets/activity-repositories-dark.svg">
                <img alt="Commits per repository" src="assets/activity-repositories-light.svg" width="100%">
            </picture>
        </td>
    </tr>
</table>

<br>

## Say hello

I live in Leipzig and work on TYPO3 projects at [Netresearch](https://www.netresearch.de).
Issues and pull requests are welcome, the
[contributing guide](https://github.com/magicsunday/.github/blob/main/CONTRIBUTING.md) covers the details.
