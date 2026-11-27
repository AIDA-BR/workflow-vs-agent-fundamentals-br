# Notícias como sinal no modelo qlib: andamento

*Atualizado em 27/11/2026. Código na branch `exp/news-signal`, pasta `news_signal/`.*

## Objetivos

1. **Carteiras:** ver se notícias usadas como feature melhoram a escolha de ações do modelo qlib (LightGBM).
2. **Sinal ambiental:** descobrir quais empresas têm o preço influenciado por notícias ambientais ou de ESG.

## Resumo

- Usamos as notícias que o fin-difusion coleta do Google News. A coleta em produção começou em **09/05/2026**, então o período do paper (2024–2025) ficou de fora.
- Tentamos recuperar notícias mais antigas no próprio Google News. A busca retroativa recupera só **21%** do que a coleta diária pega, e piora quanto mais antigo o mês. Por isso:
  - **Objetivo 1** usa só a coleta diária: 09/05 a 30/10/2026, 131 pregões.
  - **Objetivo 2** usa 12 meses (nov/2025 a out/2026), porque os grandes eventos ambientais aparecem também na busca retroativa. O resultado será conferido com uma análise só com a coleta diária.
- Baixamos o texto completo de **4.576 notícias**. Para o objetivo 2, temos **678 notícias ambientais** que citam uma das 9 empresas do paper.
- **Anotação manual:** 199 notícias anotadas. Um XGBoost treinado com elas não supera a lista de termos para dizer se a notícia é ambiental, mas prevê o efeito para a ação (boa, ruim ou neutra) com 71% de acerto. Classificamos 5 mil notícias com a regra "lista **e** modelo concordam".
- **Estudo de evento (objetivo 2):** notícias ambientais **não** fazem a ação se mexer mais que o normal, mas a ação tende a andar na direção do efeito previsto: +0,41% em dois pregões a favor da direção (p = 0,03; 58% de acerto). Nenhuma empresa, isoladamente, passa na correção para comparações múltiplas.

## O que foi feito

### 1. Notícias da produção

Copiamos a tabela `stock_news` da produção em uma sessão somente leitura, sem alterar nada no servidor.

| | |
|---|---|
| Notícias | 91.630 |
| Tickers | 562 (370 empresas) |
| Início da coleta diária | 09/05/2026 |
| Notícias da coleta diária, até 30/10 | 47.878 |
| Empresas com 30 notícias ou mais | 234 |

Observações:
- **Disponibilidade:** 92% das notícias da coleta diária têm horário real de publicação. Metade chega ao banco em até 4 horas, mas 10% levam mais de 8 dias. Para não usar no modelo uma notícia que a produção ainda não tinha visto, contamos cada notícia a partir do momento em que foi coletada.
- **Notícias anteriores a maio:** existem 41.779, mas entraram de uma vez na primeira coleta e só têm a data, sem horário. Elas foram tratadas como busca retroativa.
- **Nome da fonte no título:** todo título vem com o sufixo " - Fonte", que removemos.
- **Notícia sobre duas empresas:** fica gravada só na primeira empresa processada, porque o link é único na tabela.

### 2. Busca retroativa (nov/2025 a abr/2026)

Repetimos no Google News a busca da produção para as 9 ações do paper, mês a mês. Também acrescentamos uma busca por **nome da empresa + termos ambientais**, porque notícia ambiental costuma citar "Vale" e não "VALE3".

Para medir a qualidade, rodamos a mesma busca retroativa em maio a outubro, meses que a coleta diária já cobre:

| Mês | Notícias da coleta diária reencontradas |
|---|---|
| out/2026 | 43% |
| set/2026 | 27% |
| jun–ago/2026 | 16–18% |
| mai/2026 | 10% |

O Google deixa de devolver boa parte das notícias com o tempo, e o que sobra tende a ser o mais relevante. Isso inviabiliza features de volume de notícias (o objetivo 1), mas é aceitável para eventos ambientais grandes (o objetivo 2).

### 3. Texto completo

Os links do Google News são decodificados para o site original. Depois baixamos a página com pausa entre pedidos ao mesmo site, respeitando o `robots.txt` e sem contornar paywall, e extraímos o texto com a biblioteca trafilatura.

- Começamos pelas notícias da busca ambiental e das 9 ações: **5.483 links decodificados** e **4.576 textos extraídos**.
- Na busca ambiental, **89%** das notícias vieram com texto.
- As demais ~34 mil notícias da coleta diária ainda estão só com o título.

### 4. Limpeza e filtros

- **Limpeza:** removemos listas de "leia também" e rodapés. Isso importa porque as páginas foram baixadas meses depois, e essas listas podem citar notícias posteriores, o que vazaria informação do futuro para o modelo.
- **Citação da empresa:** o título ou o texto precisa citar o ticker ou o nome da empresa, com exclusão de homônimos ("Vale do Jequitinhonha", "Margem Equatorial", "Auren Hoffman"). Das 1.221 notícias da busca ambiental, **198 foram descartadas** por esse filtro.
- **Termos ambientais:** a primeira versão da lista de termos separa as notícias em cinco grupos. A separação é necessária porque os grupos podem mover o preço em direções opostas: uma multa tende a ser ruim para a ação, e uma licença concedida, boa.

| Grupo | Notícias (citam a empresa e têm o termo) |
|---|---|
| Licenciamento | 270 |
| Incidente ou sanção | 253 |
| Transição energética | 194 |
| Clima e água | 168 |
| ESG corporativo | 166 |
| **Total de notícias distintas** | **678** |

Uma notícia pode estar em mais de um grupo.

#### Guia de anotação por grupo

Na anotação, cada notícia recebe **um tipo principal**: o assunto que ocupa a maior parte do texto. Só é ambiental a notícia cujo assunto central é ambiental; uma menção de passagem ("a empresa também investe em sustentabilidade") não conta.

**Incidente ou sanção.** Algo deu errado no meio ambiente, ou a empresa está sendo cobrada por isso.
- *Entra:* vazamento de óleo, gás ou rejeito; rompimento ou risco em barragem; contaminação de água ou solo; desmatamento; multa ou auto de infração ambiental; ação do Ministério Público; condenação; embargo ou interdição; acordos de reparação de desastres (como Mariana).
- *Não entra:* multas de outra natureza (trabalhista, tributária, do Cade); reportagens históricas sem fato novo.
- *Efeito esperado:* em geral **ruim**. A exceção é o fim de um processo a favor da empresa, como uma absolvição.

**Licenciamento.** A empresa precisa de autorização ambiental para operar ou expandir.
- *Entra:* pedido, concessão, renovação, negação, suspensão ou contestação judicial de licença; autorização do Ibama ou de órgão estadual; estudo de impacto ambiental. O caso típico é a perfuração na Foz do Amazonas.
- *Não entra:* outorgas e concessões que não são ambientais (leilões da Aneel, contratos da ANP) e licenças de software ou de marca.
- *Efeito esperado:* licença concedida tende a ser **boa**; negada, suspensa ou contestada tende a ser **ruim**.

**Transição energética.** A empresa muda o próprio negócio para emitir menos carbono.
- *Entra:* metas e investimentos em descarbonização; emissões; créditos de carbono; captura de carbono; hidrogênio verde; biocombustíveis e combustível sustentável de aviação; projetos de baixo carbono.
- *Não entra:* a operação normal de uma geradora renovável (uma nova usina eólica da Auren é o negócio dela, não transição) e notícias sobre o setor em geral que não envolvem a empresa.
- *Efeito esperado:* em geral **neutro**. Pode ser **bom** quando abre receita nova, e **ruim** quando exige um custo grande.

**ESG corporativo.** A empresa comunica o próprio desempenho ambiental ou social.
- *Entra:* rankings e índices ESG (ISE, CDP, S&P); relatórios de sustentabilidade; programas sociais e ambientais; prêmios; patrocínios com tema de sustentabilidade.
- *Não entra:* notícias que só usam "ESG" como rótulo para um incidente. Um vazamento descrito como "risco ESG" é incidente.
- *Efeito esperado:* quase sempre **neutro**. Costuma ser material de divulgação da própria empresa.

**Clima e água.** O clima ou a disponibilidade de água afetam a operação da empresa.
- *Entra:* seca, estiagem e crise hídrica; nível de reservatórios; chuvas e enchentes que atingem instalações; risco hidrológico (GSF); El Niño e La Niña; bandeiras tarifárias, quando motivadas pela situação dos reservatórios.
- *Não entra:* notícias de clima sem relação com a empresa, como uma enchente numa cidade onde ela só distribui energia, sem impacto citado na operação; reservatórios de petróleo (jazidas), que não têm a ver com água.
- *Efeito esperado:* depende do negócio. Seca costuma ser **ruim** para hidrelétricas e **boa** para térmicas como a Eneva.

**Outro.** Assunto ambiental que não cabe nos grupos acima (por exemplo, biodiversidade ou comunidades tradicionais sem conflito com a empresa). Use pouco: se muitas notícias caírem aqui, a lista de grupos precisa mudar.

**Sobre a empresa.** Marque "sim" quando a empresa é protagonista da notícia; "só cita" quando ela aparece numa lista, como exemplo ou como contexto; "não" quando a notícia é sobre outra coisa, como homônimos ("Vale do Paraíba") ou outra empresa com nome parecido.

**Boa, ruim ou neutra.** Pense no efeito provável sobre o valor da ação na semana seguinte, do ponto de vista de um investidor, e não no mérito ambiental. Uma licença para perfurar numa área sensível pode ser ruim para o meio ambiente e boa para a ação. Na dúvida, marque neutra.

**Por empresa:** PETR4 279 · VALE3 178 · CPLE3 67 · ENEV3 62 · AURE3 26 · EQTL3 24 · RECV3 24 · ALUP11 17 · EALT4 1.

## Exemplos de notícias

Títulos reais da base, com o grupo atribuído pela lista de termos.

**Incidente ou sanção**
- 18/12/2025 · PETR4 · Agência Brasil: *Vazamento de gás paralisa plataforma da Petrobras na Bacia de Campos*
- 04/11/2025 · VALE3 · Instituto Guaicuy: *10 anos do rompimento da barragem de Fundão: a Vale sabia.*
- 30/01/2026 · VALE3 · MPF: *MPF pede bloqueio de R$ 1 bilhão da Vale e interrupção de atividades após vazamento em mina*

**Licenciamento**
- 12/03/2026 · ENEV3 · Vocativo: *Eneva recebe licença para perfurar gás em área sensível do Amazonas*
- 29/09/2026 · ALUP11 · Canal Rural: *Alupar obtém licença ambiental no Peru para projeto de subestação Puno Sur*
- 02/12/2025 · PETR4 · Agência Brasil: *MPF pede anulação de licença ambiental da Petrobras no pré-sal*

**Transição energética**
- 11/11/2025 · PETR4 · Agência Petrobras: *Petrobras e BNDES lançam primeiro edital do ProFloresta+ para adquirir 5 milhões de créditos de carbono*
- 30/09/2026 · AURE3 · Valor Econômico: *Uma nova frente de negócios: créditos de carbono*

**ESG corporativo**
- 19/02/2026 · CPLE3 · Cenário Energia: *Copel consolida liderança em ESG e ingressa no Top 10% do setor elétrico mundial em ranking da S&P Global*
- 27/01/2026 · VALE3 · Brazil Journal: *Vazamento em minas da Vale tem pouco impacto operacional; "risco é ESG"*

**Clima e água**
- 25/01/2026 · VALE3 · G1: *Reservatório da Vale, em Congonhas, transborda e atinge área da CSN*
- 24/06/2026 · AURE3 · MegaWhat: *Auren pede à Aneel revisão de cálculo na repactuação do GSF de Porto Primavera*
- 14/05/2026 · ENEV3 · InfoMoney: *Ações listadas na B3 podem ser impactadas com o El Niño deste ano; veja quais*

### Ruído que o filtro de citação remove

- *Lista secreta do grupo Dialog de Peter Thiel expõe políticos...* (entrou como AURE3 por causa de "Auren Hoffman")
- *Substância que vazou e tingiu água de córrego em Taubaté é identificada, diz Cetesb* (entrou como VALE3, mas não é da Vale)
- *Lei ambiental vale, mas STF ainda pode mudar a regras* ("vale" como verbo)

### Ruído que ainda passa e motiva a anotação

- *Agência Ambiental do Vale celebra 1.000º licenciamento*: é do Vale do Paraíba, não da Vale.
- *Desafio Energia Petrobras leva esporte e sustentabilidade a diversas cidades brasileiras*: divulgação, sem efeito esperado no preço.

Notícias com o termo ambiental só no texto misturam ruído e casos importantes. Um exemplo importante: *Petrobras vai perfurar três novos poços na Foz do Amazonas a partir de janeiro*.

### 5. Anotação e classificador

As 199 notícias anotadas à mão (`anotacoes_ambientais_2026-11-27.zip`) mostraram:

| Como a notícia entrou na amostra | Eram de fato ambientais |
|---|---|
| Termo ambiental no título | 77 de 79 (97%) |
| Termo só no texto | 63 de 80 (79%) |
| Nenhum termo da lista | 12 de 40 (30%) |

Treinamos com elas um XGBoost sobre TF-IDF do título e do texto, mais as contagens da lista de termos, e comparamos com a lista e com uma regressão logística por validação cruzada (5 partes, 5 sorteios):

| | Lista de termos | Regressão logística | XGBoost |
|---|---|---|---|
| Ambiental: precisão | 88% | 95% | 87% |
| Ambiental: cobertura | 92% | 78% | 91% |
| Ambiental: F1 | 90% | 86% | 89% |
| Tipo: acurácia | 76% | 77% | 77% |
| Efeito (boa/ruim/neutra): acurácia | — | 69% | 71% |

- **Ambiental?** Com 199 exemplos, o modelo não supera a lista. A regra final exige que **os dois concordem**: precisão de 92% e cobertura de 86%. Para o estudo de evento, um falso evento custa mais que um evento perdido.
- **Efeito:** é o ganho do modelo, já que a lista não prevê efeito. Um chute ao acaso acertaria 33%.
- **Coleta diária fora:** o modelo **não generaliza** para as notícias da coleta diária, que buscam pelo código da ação e trazem muito noticiário de mercado. Numa amostra de 20 marcadas como ambientais, só 3 ou 4 eram. Por isso o estudo de evento usa só a busca ambiental, que é o mesmo tipo de texto das anotações.

### 6. Estudo de evento (objetivo 2)

Para cada notícia ambiental sobre uma das empresas, medimos o retorno da ação que não é explicado pelo mercado (BOVA11) e pelo setor, nos pregões [0, +1] em torno da notícia. Notícias seguidas da mesma empresa viram um único evento. Foram **129 eventos** (549 notícias), de nov/2025 a out/2026.

- **A ação se mexe mais que o normal? Não.** O tamanho médio do movimento nos dias de notícia ambiental (|SCAR| de 0,90) é quase o de dias sorteados sem notícia (0,84; p = 0,17).
- **A ação anda na direção do efeito previsto? Sim, de leve.** Multiplicando o retorno por +1 quando o efeito é bom e -1 quando é ruim, a média é **+0,41% em dois pregões** (p = 0,03) e +0,67% em seis, com a direção certa em 58% dos eventos. Por tipo, licenciamento (+0,79%) e incidente ou sanção (+0,37%) puxam o resultado, mas nenhum tipo é significativo sozinho.
- **Sem antecipação:** nos 5 pregões antes da notícia não há movimento anormal (p entre 0,16 e 0,97), então o resultado não é só reação a algo que o mercado já sabia.
- **Por empresa:** nenhuma passa na correção de Benjamini-Hochberg. A Vale é a mais perto: +0,86% a favor da direção, com p de 0,04 antes da correção e 0,23 depois. ALUP11, EQTL3 e RECV3 têm poucos eventos para um veredito.
- **Só no período da coleta diária (mai–out/2026):** mesma direção (+0,37%, 61% de acerto), mas com 49 eventos o resultado não é significativo (p = 0,12).

Leitura: o sinal ambiental existe no **agregado e na direção**, é pequeno e não dá para atribuí-lo a empresas específicas com 12 meses de dados. Os maiores movimentos isolados vêm de outros fatos do mesmo dia (por exemplo, +18% da Eneva em 18/03/2026, numa notícia de licença classificada como neutra).

## Limitações

- **Janela curta:** cerca de 6 meses para o objetivo 1 e 12 para o objetivo 2. Se nenhum efeito aparecer, a conclusão é "sem evidência nesta janela", não "sem efeito".
- **Cobertura desigual:** PETR4 e VALE3 concentram a maior parte das notícias, e EALT4 quase não tem nenhuma.
- **Notícias antigas sem horário:** nos meses da busca retroativa, não dá para separar a reação do mesmo dia da reação do dia seguinte.
- **Viés da busca por código:** a coleta de produção busca pelo código da ação, o que favorece notícias de mercado ("PETR4 sobe 3%"), que muitas vezes reagem ao preço em vez de antecipá-lo.
- **Texto baixado depois:** o texto foi baixado meses após a publicação e pode ter sido editado.
- **Sem comparação com o paper:** a Tabela 1 do paper não pode ser comparada diretamente, porque os agentes LLM rodaram em 2024–2025.
- **Efeito previsto por modelo:** fora das 199 anotadas, o efeito de cada notícia vem do classificador, que acerta 71%. Os erros enfraquecem o resultado com sinal, então o efeito real pode ser maior.
- **Outros fatos no mesmo dia:** o estudo não remove dias com divulgação de resultado ou outros fatos relevantes da empresa.
- **Calendário do bundle:** a partir de ago/2026, o calendário do bundle de produção (`b3_latest.tar.gz`) inclui domingos e feriados sem preço. O estudo de evento descarta esses dias. O modelo qlib de produção usa o mesmo calendário e deve ser verificado.

## Próximos passos

1. **Notícias como feature (objetivo 1):** contagem, volume anormal, tom e TF-IDF de título e de texto, comparados com o modelo atual em walk-forward na coleta diária (mai–out/2026). O resultado do estudo de evento sugere testar também o **efeito previsto** das notícias ambientais como feature.
2. **Mais dados para o objetivo 2:** a coleta diária segue acumulando notícias. Rodar o estudo de evento de novo em alguns meses deve dar poder para separar empresas.
3. **Classificador melhor para a coleta diária:** anotar uma amostra de notícias de mercado, para o modelo aprender a separar uma menção de passagem de uma notícia ambiental de fato.
