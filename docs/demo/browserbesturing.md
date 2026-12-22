# Browserbesturing voor Claude Code-sessies

Een interactieve Claude Code-sessie bedient Chrome via de extensie Claude in Chrome.
Deze pagina beschrijft hoe een sessie de koppeling controleert en wie welke browserstap doet.

De koppeling is op 2026-12-22 getest op de Mac van de maintainer.
Op de Beelink is de koppeling niet getest.
Controller-runs hebben geen browserbesturing, omdat ze zonder display in de devcontainer draaien.

## Koppeling maken

De maintainer doet deze stappen één keer per machine.

1. Installeer de extensie volgens de [handleiding van Claude Code](https://code.claude.com/docs/en/chrome).
2. Log in de extensie in met hetzelfde Claude-account als in Claude Code.
3. Houd Chrome open tijdens de sessie.

## Koppeling controleren

De sessie doet deze stappen vóór de eerste browserstap.

1. Zoek de tools met `ToolSearch`.

   ```text
   select:mcp__claude-in-chrome__list_connected_browsers,mcp__claude-in-chrome__tabs_context_mcp,mcp__claude-in-chrome__navigate
   ```

2. Controleer dat het resultaat de drie tools toont.
3. Roep `mcp__claude-in-chrome__list_connected_browsers` aan.
4. Controleer dat de lijst een browser op deze machine bevat.
5. Open een testpagina in een nieuwe tab en lees de tekst.
6. Sluit de tab.

Gevonden tools bewijzen alleen dat Claude Code de extensie kent.
Een browser in de lijst van stap 3 bewijst dat Chrome verbonden is.

Is de lijst leeg, vraag de maintainer dan om Chrome te openen en de login in de extensie te controleren.

## Verdeling van de browserstappen

| Stap | Wie |
|---|---|
| Consolestappen in een al ingelogde sessie, zoals in de Zitadel-console | agent |
| Een pagina lezen of een resultaat controleren | agent |
| Inloggen met een echt account, zoals een Entra-account | maintainer |
| Een wachtwoord of MFA-code invoeren | maintainer |
| De extensie installeren, inloggen in de extensie en een site toestaan | maintainer |

De agent werkt in een eigen tab en sluit die na afloop.
Vraagt een pagina om een login, dan stopt de agent en vraagt hij de maintainer om in te loggen.
Daarna gaat de agent verder in dezelfde tab.
