# Data Warehouse do ENEM 2015

Nosso projeto pega os dados do ENEM 2015 (INEP) e monta um DW com a nota média de vários grupos de participantes, por cidade onde a prova foi feita.

Com ele dá para responder perguntas como:

- Qual a média de Matemática dos participantes de classe baixa em uma cidade?
- Qual a diferença na nota de redação entre homens e mulheres?
- Como a média de cada raça se compara à média geral do país?

**Alunos**: Gustavo Teixeira, Pedro Chaboudt Quintaes e Miguel Enne.

---

## Motivação

O arquivo original do ENEM é enorme; consultar isso toda vez seria lento.

Então o script `main.py` lê o arquivo uma vez só, calcula as médias de todos os grupos que nos interessam e guarda o resultado em um banco SQLite pequeno (`data/dw/enem.sqlite`). Depois disso, qualquer pergunta vira uma consulta rápida.

## Esquema

**`dim_cidade`**: a lista de cidades.

| **Coluna**          | **O que é**                                     |
| ------------------- | ----------------------------------------------- |
| municipio_aplicacao | Código IBGE da cidade onde a prova foi aplicada |
| municipio_nome      | Nome da cidade                                  |

**`fato_media_grupo_cidade`**: as médias. Cada linha é um grupo de pessoas, definido por estas colunas:

| **Coluna**            | **Valores possíveis**                                                          |
| --------------------- | ------------------------------------------------------------------------------ |
| municipio_aplicacao   | Código da cidade                                                               |
| raca                  | branca, preta, parda, amarela, indígena, não declarada                         |
| classe_renda_familiar | classe baixa, classe média-baixa, classe média, classe média-alta, classe alta |
| faixa_etaria          | entre 10 e 20, entre 21 e 30, entre 31 e 40, entre 41 e 50, mais de 50         |
| estado_civil          | não informado, solteiro, casado, viúvo, divorciado                             |
| genero                | masculino, feminino                                                            |

E, para cada grupo, as médias das notas: `media_nota_cn` (Ciências da Natureza), `media_nota_ch` (Ciências Humanas), `media_nota_lc` (Linguagens), `media_nota_mt` (Matemática), `media_nota_comp1` a `media_nota_comp5` (competências da redação) e `media_nota_redacao`.

Quando uma coluna do grupo está **vazia (NULL)**, significa **"todos"**. Exemplos:

| **Cidade** | **Raça** | **Classe**  | **Faixa**     | **Est. civil** | **Gênero** | **O que a linha mostra**              |
| ---------- | -------- | ----------- | ------------- | -------------- | ---------- | ------------------------------------- |
| 3550308    | branca   | classe alta | entre 21 e 30 | solteiro       | feminino   | Um grupo bem específico dessa cidade |
| 3550308    | vazio    | vazio       | vazio         | vazio          | vazio      | Todo mundo dessa cidade              |
| vazio      | parda    | vazio       | vazio         | vazio          | vazio      | Todas as pessoas pardas do país      |
| vazio      | vazio    | vazio       | vazio         | vazio          | vazio      | Todo mundo do país                   |

Todas as 64 combinações de "específico" ou "todos" (2⁶, pois são 6 colunas) já são calculadas pelo ETL. Por isso, as consultas são só uma busca, sem conta nenhuma.

As médias dos grupos "todos" são calculadas com **todas as pessoas**, e não fazendo a média das médias (isso daria um número errado, porque os grupos têm tamanhos diferentes).

---

## Como rodar

### Requisitos

- **Python 3.9+**
- **Espaço em disco:** uns 4,1 GB para o arquivo do ENEM, mais um pouco para o banco gerado.
- **Memória:** 8 GB de RAM ou mais é o ideal.
- **Internet:** só para baixar os dados e instalar as bibliotecas.

### Instalação

Abra o terminal **dentro da pasta do projeto** e rode:

```bash
pip install pandas jupyter
```

O `jupyter` só é necessário se você quiser usar o notebook de testes.

### ETL

Ainda na pasta do projeto, com o ambiente ativado:

```bash
python main.py
```

Vai levar alguns minutos. No terminal você verá:

1. `... rows read`: o script lendo o arquivo aos poucos;
2. `cube: ... rows written`: o script calculando e salvando as médias;
3. Por fim, algo como: `done: 2,276,940 fact rows, ... cities`. Isso quer dizer que acabou.

Não feche o terminal até essa última mensagem aparecer. Se rodar de novo, o banco é refeito do zero.

### Data Warehouse (DW)

O jeito mais fácil de testar nosso DW é através do notebook:

```bash
jupyter notebook testing_dw.ipynb
```

Abra a partir da pasta do projeto (senão ele não acha o banco) e use **Run All**.
