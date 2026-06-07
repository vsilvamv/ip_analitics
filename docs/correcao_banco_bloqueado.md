# Correção do erro `sqlite3.OperationalError: database is locked`

Esta versão corrige duas causas comuns do erro:

1. **Escrita aninhada no SQLite durante a inicialização**: o cadastro das APIs padrão registrava log abrindo uma segunda conexão enquanto a primeira ainda estava gravando.
2. **Banco dentro de pasta sincronizada pelo OneDrive**: no Windows, o banco agora fica por padrão em `%LOCALAPPDATA%\\GeoAnalytics\\data\\geo_analytics.db`, reduzindo bloqueios por sincronização.

Também foram adicionados:

- `timeout=30` na conexão SQLite;
- `PRAGMA busy_timeout=30000`;
- `PRAGMA journal_mode=WAL`;
- `PRAGMA synchronous=NORMAL`;
- script `REPARAR_BANCO_BLOQUEADO.bat` para limpar arquivos temporários `.db-wal` e `.db-shm` quando necessário.

Se o erro persistir, feche todos os terminais do app e abra apenas uma instância do `INICIAR_APP.bat`.
