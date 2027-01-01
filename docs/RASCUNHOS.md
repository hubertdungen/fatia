# Transferir rascunhos (v1.32.0)

No menu **☰ → Dados → Exportar rascunhos**, selecionar uma ou mais propostas
(Todos/Nenhum ajudam), verificar cliente, título e total, e **Confirmar**.
No outro aparelho, **☰ → Dados → Importar rascunhos**, escolher o JSON,
verificar a lista e **Confirmar**. **Cancelar** não aplica nada.

A importação acrescenta novas abas e mantém a aba atual e todas as anteriores.
Repetir o mesmo ficheiro não duplica abas: a identidade de origem é conservada,
inclusivamente depois de reexportar. As propostas continuam editáveis. Custos,
impostos, margens, filamentos, máquinas, portes e cabeçalho são capturados no
ficheiro e usados só nas contas da respetiva aba. As Definições e a marca global
do destino não são substituídas. Alterar Definições no destino não recalcula o
preço capturado de uma aba importada; editar os itens/quantidades dessa aba sim.
As abas normais continuam a partilhar as Definições, como antes. Exportar
recalcula as abas inativas com as definições efetivas do momento.

**Memória remota:** leitura e gravação do snapshot ficam suspensas enquanto
existirem abas importadas, para não substituir nem transmitir as propostas.
O login e a leitura autorizada do logótipo continuam disponíveis. Para voltar
à sincronização habitual, exportar o que se pretende guardar e fechar as abas
importadas. A transferência nunca chama Bobina, stock, clientes ou registos.
Referências a registos/baixas não viajam; o número de folha existente é mantido.

O Exportar/Importar antigo continua a transferir definições no formato anterior.
Não contém cliente nem todas as abas; usar os novos comandos para propostas.
O novo JSON tem `format: fatia-drafts`, `version: 1`: máximo 60 propostas,
8 MiB por ficheiro e 60 abas no destino. Armazenamento insuficiente ou total
incompatível cancelam a importação inteira. O esquema rejeita chaves estranhas,
versões desconhecidas, números inválidos, IDs repetidos e imagens não raster
ou remotas. Texto de cliente/título é tratado como texto; o ficheiro não inclui
sessão, tokens, credenciais, presets, histórico ou memória remota.
O conteúdo inclui dados dos clientes selecionados: o utilizador escolhe onde
conservar/partilhar o ficheiro. Não existe upload automático.

## Backup e reversão

Antes do commit local da importação, guarda-se o estado anterior em
`localStorage['fatia:ultimo'].draft_backup`, na mesma escrita atómica que as
novas abas. A cópia não é exportada nem enviada à Memória; só a última é mantida.
As abas anteriores também continuam abertas e intactas. Para desfazer apenas
uma importação, fechar as novas abas (a app pede confirmação se tiverem conteúdo).
Não é necessário repor definições nem base de dados.

Rollback da publicação: reverter o commit de merge desta alteração com
`git revert -m 1 <merge>`, fazer push para `main` e atualizar o NAS com
`git pull --ff-only`. Não há migração de dados nem alteração do servidor.
Antes de um rollback de código, exportar eventuais abas importadas: versões
antigas não entendem os contextos de preços. O backup de código anterior está
em `~/.local/share/fatia-backups/drafts-20270101-code.bundle`.

## Validação reproduzível, exclusivamente com dados fictícios

```
CHROME=/caminho/do/chrome NODE_PATH=~/Despensa/node_modules node test_drafts.js /tmp/fatia-evidencia
CHROME=/caminho/do/chrome NODE_PATH=~/Despensa/node_modules node test_login_orcamento.js /tmp/fatia-evidencia
python3 test_marca.py
python3 test_custo_claude.py
```

A suíte de rascunhos bloqueia rede externa e usa dois perfis e duas origens
loopback. Cobre ficheiros reais (download e seleção), uma/todas, propostas com
preços e taxas diferentes do destino, igualdade do conteúdo PDF e valores,
folha/cliente/itens/abas, persistência, edição, cancelar, repetição, versão,
esquema, tamanho, entradas inválidas, discrepância de total, XSS, abas antigas,
totais inativos e uma resposta tardia da Memória. A regressão de login usa
um servidor e utilizadores temporários; não acede aos dados de produção.
