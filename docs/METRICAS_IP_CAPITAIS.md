# Métricas de IP e análise comparativa de capitais

Esta versão inclui análise de **IP (Iluminação Pública)** e comparação entre capitais brasileiras, sem abandonar o princípio metodológico de usar somente dados reais disponíveis.

## Fontes reais usadas

- **OpenStreetMap/Overpass**: ativos urbanos georreferenciados, incluindo `highway=traffic_signals`, `highway=street_lamp`, `highway=bus_stop` e `public_transport=platform`.
- **IBGE/Conecta Gov**: referência territorial de municípios.
- **ANEEL Dados Abertos**: referência tarifária para energia elétrica.
- **PRF Dados Abertos**: acidentes em rodovias federais, fonte complementar para segurança viária.
- **Upload municipal**: caminho preferencial para base urbana real de sinistros/BOAT/BAT.

## Tabelas adicionadas

- `fato_metricas_ip`: métricas de iluminação pública, semáforos, pontos de ônibus, economia e qualidade por município/capital.
- `fato_ranking_capitais`: ranking comparativo quando o escopo `Todas as capitais brasileiras` é selecionado.

## Interpretação científica

A métrica de IP é uma estimativa baseada em pontos reais mapeados no OSM. Ela demonstra a capacidade da arquitetura de gerar evidências de baixo custo, mas não substitui inventário oficial de iluminação pública. Para publicação científica, a limitação deve ser explicitada como parte da governança e da honestidade metodológica.
