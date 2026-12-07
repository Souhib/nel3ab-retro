# check=skip=InvalidDefaultArgInFrom
# Notre Refresh (ADR D84): Refresh v3.7.2 (révision 4060ec45) avec les chiffres de l'archive 2023.
#
# Construit par `construire.py`, jamais à la main: il vérifie la source, pose son identité git,
# applique la retouche et donne les empreintes ci-dessous. Le contexte est la source préparée.
#
# Deux images par empreinte, déjà présentes sur la machine (`--pull` n'est jamais passé):
# - le SDK .NET 9.0.312, celui dont le compilateur et le runtime sont nommés dans les PDB de
#   l'image officielle (Roslyn 4.14.0-3.26064.1, runtime 9.0.14);
# - l'image officielle de Refresh v3.7.2, celle que l'atelier faisait tourner jusqu'ici.
ARG SDK
ARG AMONT

# La compilation, à l'image de l'étape « build » du Dockerfile de Refresh: même dossier
# (/build, qui entre dans les PDB), mêmes commandes. La restauration NuGet est la seule étape
# qui a le réseau; la compilation n'en a aucun.
#
# Une seule différence: l'audit NuGet est coupé (`NuGetAudit=false`). Le 7 décembre 2026, il
# refusait la restauration de Refresh.Core (avertissements en erreurs) sur sept avis publiés
# depuis la construction de l'image officielle: MailKit 4.14.1 (GHSA-9j88-vvj5-vhgr, modéré) et
# SixLabors.ImageSharp 3.1.12 (GHSA-j3p4-wp97-rph4, -j9gm-c75j-xc9q, -jjfr-hcj7-qf5w,
# -v76p-62qx-wwq2, élevés; -gwg2-r3hj-4w44, -wmxv-xphr-5c9g, modérés). Ces paquets sont ceux de
# l'image officielle, que l'atelier faisait déjà tourner: la retouche n'en change aucun. L'audit
# ne joue que sur la restauration, pas sur ce que la compilation produit (la preuve de la source
# le montre: l'amont recompilé ainsi égale l'image officielle).
FROM ${SDK} AS compilation
WORKDIR /build
COPY . .
RUN dotnet restore --use-current-runtime /p:Configuration=Release -p:NuGetAudit=false
RUN --network=none find /root/.nuget/packages -name '*.nupkg' -exec sha256sum {} + \
        | sed 's|/root/.nuget/packages/||' | sort -k2 > /build/paquets-nuget.sha256 \
    && dotnet --version > /build/sdk-version.txt
RUN --network=none dotnet publish Refresh.GameServer -c Release \
        --property:OutputPath=/build/publish/ --no-restore --no-self-contained

# Ce que la construction rend pour le manifeste et la preuve de la source: tout ce que la
# publication a produit, la liste des paquets NuGet et la version du SDK.
FROM scratch AS assemblages
COPY --from=compilation /build/publish/publish/ /publish/
COPY --from=compilation /build/paquets-nuget.sha256 /build/sdk-version.txt /

# L'image: l'officielle, et par-dessus SEULEMENT les assemblages dont la retouche change le
# code, avec le propriétaire et le mode que ces six fichiers ont dans l'image officielle:
# 1001:1001 et 0644, comme les vingt fichiers que le projet construit (lus par `docker save` le
# 7 décembre 2026; 0744 est le mode des 54 DLL de NuGet, pas celui de ces fichiers).
FROM ${AMONT} AS image
ARG RECETTE
ARG CORRECTIF
ARG SOURCE
COPY --from=compilation --chown=1001:1001 --chmod=0644 \
    /build/publish/publish/Refresh.Database.dll \
    /build/publish/publish/Refresh.Database.pdb \
    /build/publish/publish/Refresh.GameServer.dll \
    /build/publish/publish/Refresh.GameServer.pdb \
    /build/publish/publish/Refresh.Interfaces.Game.dll \
    /build/publish/publish/Refresh.Interfaces.Game.pdb \
    /refresh/app/
LABEL nel3ab.refresh.recette="${RECETTE}" \
      nel3ab.refresh.correctif="${CORRECTIF}" \
      nel3ab.refresh.source="${SOURCE}" \
      org.opencontainers.image.title="Refresh (nel3ab)" \
      org.opencontainers.image.version="${RECETTE}" \
      org.opencontainers.image.description="Refresh v3.7.2 modifié par nel3ab: les chiffres de l'archive 2023 ajoutés aux statistiques des niveaux (ADR D84)"
