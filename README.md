# Tibia Atlas

Guia interativo e autocontido para consulta dos dados do cliente, na versão 1.16.

## Acessar

<https://leodantas70.github.io/tibia-atlas/>

## Conteúdo

- página inicial de últimas alterações, com histórico organizado por versão e categoria
- 173 criaturas e 24.559 registros de spawn
- filtros de criaturas por HP e experiência mínimos/máximos
- mapa interativo com 581 blocos dos andares 0–18
- 1.110 itens com atributos (corpos removidos da listagem) e 1.227 preços de referência
- 154 NPCs, incluindo Thorgar, e 2.396 registros de comércio
- bosses, rotas e 16.509 conexões de navegação
- 1.525 prévias gráficas de itens e aparências

O site está contido integralmente em `index.html` e não exige servidor de aplicação ou banco de dados.

## Atualização dos Assets

Execute `tools/update-atlas.ps1` depois de qualquer alteração nas pastas `Assets` ou `Automap` do projeto `oldfasterot7.4`. O processo:

- registra tamanho e SHA-256 de todos os arquivos usados;
- reextrai criaturas, HP, experiência, loot e posições de `spawns.ofsp`;
- reextrai atributos de `itemstats.ofis`, preços de `itemprices.ofip` e comércio de `npctrade.ofnt`;
- reextrai objetos de `Tibia.dat`, a contagem de sprites e prévias gráficas novas;
- recria o mapa a partir dos arquivos `.map` efetivamente usados pelo `Tibia.exe`, incluindo áreas exploradas localmente;
- remove corpos (`dead`, `slain`, `remains` e `corpse`) da aba de itens;
- mescla descrições confirmadas de `data/item_descriptions.json`;
- reaplica preços de comércio confirmados de `data/trade_overrides.json`;
- mescla NPCs confirmados que não comercializam itens a partir de `data/manual_npcs.json`;
- inclui a aba **Quests** somente quando `data/quests.json` contém recompensas confirmadas.

Peso, proteções e conteúdo de baús não estão presentes nos arquivos do cliente analisados. Por isso esses campos devem ser adicionados somente a partir de uma descrição observada no jogo ou de outra fonte confirmada. O arquivo `questnav.ofnv` contém rotas de navegação, não recompensas.

## Observações

Os dados foram extraídos dos arquivos fornecidos ao projeto. Chances de drop, categorias e o sentido de compra/venda são inferidos das estruturas disponíveis e podem não corresponder ao estado atual de um servidor.

Projeto independente, sem afiliação com a CipSoft GmbH. Tibia e os respectivos elementos visuais pertencem aos seus titulares.
