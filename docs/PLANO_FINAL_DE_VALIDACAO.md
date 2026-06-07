# Plano final de validação científica — Geo Analytics

Esta versão foi preparada para atacar os pontos que reduziam a força científica do artigo:

## 1. Dados reais versus fallback

O modo publicação fica ativo por padrão. Se a PRF ou o OSM falharem, o sistema registra a falha e não injeta dado demonstrativo automaticamente. Isso evita que dados simulados sejam confundidos com evidência empírica.

## 2. Sensibilidade energética

O valor de economia anual deixa de ser apresentado como número único absoluto e passa a ter três cenários: conservador, base e otimista. A validação técnica local permanece obrigatória.

## 3. Validação externa

A nova aba de validação externa coleta notas de especialistas em utilidade, clareza, rastreabilidade, aplicabilidade e confiabilidade. Isso reforça a etapa Evaluation do Design Science Research.

## 4. Publicação pública

A aba de publicação gera um site estático em `/docs`, com dados em CSV e JSON, pronto para GitHub Pages. Isso sustenta transparência operacional e reprodutibilidade.

## 5. Limites mantidos de forma honesta

O aplicativo continua informando que o OpenStreetMap é fonte inicial colaborativa, não inventário oficial, e que as intervenções são preliminares.
