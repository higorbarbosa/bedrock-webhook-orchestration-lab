# Hands-on | Microsserviços de IA generativa orientados a eventos com Amazon API Gateway, EventBridge e Amazon Bedrock

[English](README.md) · **OrderPulse** · AIP-C01 · Task 2.3 · Skill 2.3.2

Ao integrar IA a um sistema que já está em produção, uma das primeiras decisões é separar o que precisa aparecer na tela na hora do que pode acontecer em segundo plano.

## Conhecendo o OrderPulse

O OrderPulse é uma aplicação de triagem para uma loja virtual. Quando um cliente pede o cancelamento de um pedido, ela identifica o motivo da reclamação e ajuda a equipe a decidir quais casos merecem atenção primeiro.

Quem já esperou dez dias por uma entrega quer uma confirmação de que a loja recebeu o pedido de cancelamento. Precisa esperar também pela análise do modelo?

Vamos enviar a mesma reclamação por duas rotas. Uma espera pela classificação do Nova Micro. A outra confirma o recebimento e continua em segundo plano. Também vamos repetir o webhook e simular uma falha. Nenhum pedido real será cancelado.

Depois, vamos testar uma mudança no prompt ao publicar uma nova versão da função Lambda.

![O painel local reproduz os dados de uma execução real na AWS.](images/shot1.png)

*O painel local reproduz os dados de uma execução real na AWS.*

**Duração** de 35 a 45 minutos · **Região** us-east-1 · **Custo estimado** abaixo de US$ 1 para uma rodada curta com limpeza ao final. As seis chamadas ao modelo consumiram 702 tokens na amostra. A cobrança pode variar.

## Do webhook assinado ao alerta de atendimento

![O fluxo numerado é assíncrono. A letra S marca o atalho síncrono.](architecture/flow-pt.png)

*O fluxo numerado é assíncrono. A letra S marca o atalho síncrono.*

1. O CloudShell simula o sistema legado. Ele assina o timestamp, um ponto e os bytes exatos do JSON com HMAC-SHA256.

2. O API Gateway verifica a chave do plano de uso para medir e limitar o tráfego. A função Lambda valida a assinatura, a tolerância de cinco minutos e os campos.

3. A função receptora usa uma gravação condicional no DynamoDB para guardar o ID do evento e o hash do corpo. Um pedido pode ter vários eventos.

4. A função publica um evento Cancellation e confere o resultado da entrada em PutEvents antes de responder com 202.

5. Uma regra filtra lab.orderpulse e Cancellation e encaminha apenas o objeto detail ao fluxo Standard.

6. O Step Functions invoca o alias live. No caminho S, a função receptora chama o alias diretamente e aguarda.

7. Dos dados do cliente, a função envia apenas o motivo à API Converse do Bedrock. O modelo sugere categoria, sentimento e ação.

8. A função aplica a regra de prioridade e salva a classificação no DynamoDB.

9. O CloudWatch Logs registra os IDs do evento e da chamada ao modelo, o tempo e os tokens para correlação.

10. Apenas o ramo assíncrono HIGH publica o ID do evento no SNS. Uma fila SQS temporária recebe a mensagem para conferência.

<details><summary>Visão compacta dos dois fluxos</summary>

```mermaid
flowchart LR
 A[API Gateway] --> B[Lambda]
 B -->|sync| C[Worker]
 B -->|async| D[EventBridge] --> E[Step Functions]
 E --> C --> F[Bedrock]
 C --> G[DynamoDB]
 E -->|HIGH| H[SNS] --> I[SQS]
```
</details>

## Pré-requisitos

- Conta AWS de laboratório com CloudShell e acesso ao Amazon Nova Micro em US East (N. Virginia).
- Permissões para criar e excluir os serviços do diagrama via CloudFormation, criar e passar funções IAM, ler a chave da API e os logs, consultar execuções e publicar versões do Lambda.
- O CloudShell já traz Python, boto3, Git e jq. Você pode começar aqui sem instalar a AWS CLI localmente ou executar outro lab.

### 1. Implante a integração

#### Conhecendo a estrutura do projeto

📂 **bedrock-webhook-orchestration-lab/**<br>
├─ 📄 [`receiver.py`](receiver.py) — recebe webhooks<br>
├─ 📄 [`worker.py`](worker.py) — processa eventos<br>
└─ 📄 [`stack.py`](stack.py) — define a integração

☁️ **O que vamos criar na AWS?**

A implantação começa com `lab.py deploy`. API Gateway e Lambda recebem pedidos. O EventBridge distribui eventos, o SQS absorve picos, o Step Functions coordena o processamento e o DynamoDB acompanha pedidos.

Entre no console da AWS, selecione **N. Virginia**, abra o **CloudShell** na barra superior e aguarde o terminal. Execute os comandos abaixo na mesma sessão.

```bash
git clone https://github.com/higorbarbosa/bedrock-webhook-orchestration-lab.git op232
cd op232
ls -1
```

Confira se a listagem inclui `receiver.py`. Se faltar, confira a pasta com `pwd` antes de continuar.

```bash
python3 -u lab.py deploy
```

![Clone o repositório e inicie a implantação no CloudShell.](images/aws1.png)

*Clone o repositório e inicie a implantação no CloudShell.*

Aguarde CREATE_COMPLETE. O arquivo [stack.py](stack.py) define um endpoint REST público regional que exige chave de API. A chave mede o consumo. A autenticação de quem envia depende do segredo compartilhado do HMAC. Mantenha o arquivo .orderpulse em sigilo e no diretório até a limpeza.

```bash
python3 lab.py inventory
```

![Confira Rule, Live e Attach antes dos testes.](images/aws2.png)

*Confira Rule, Live e Attach antes dos testes.*

### 2. Execute o cliente legado

O comando executa todos os casos, inclusive a rajada. Nos próximos passos vamos consultar as respostas salvas sem reenviar os pedidos.

```bash
python3 -u lab.py run
```

![Oito cenários seguidos de doze reenvios.](images/aws3.png)

*Oito cenários seguidos de doze reenvios.*

```bash
jq '.cases[0].order' run.json
```

![Evento original do pedido OP-1042.](images/aws6.png)

*Evento original do pedido OP-1042.*

Abra [lab.py](lab.py) e procure examples(). O campo id identifica o evento, e order identifica a compra. O campo mode define o caminho. Já retry ativa uma falha controlada em um dos testes assíncronos. Compare as duas mensagens.

![Um cliente Plus relata um atraso na entrega.](images/shot2.png)

*Um cliente Plus relata um atraso na entrega.*

![Um cliente Standard encontrou um preço menor.](images/shot3.png)

*Um cliente Standard encontrou um preço menor.*

### 3. Compare o que chega ao cliente da API

![Só o código HTTP não distingue as duas respostas 200.](images/shot4.png)

*Só o código HTTP não distingue as duas respostas 200.*

```bash
jq '.cases[0].body' run.json
```

![A resposta síncrona já contém uma recomendação.](images/aws7.png)

*A resposta síncrona já contém uma recomendação.*

![O cliente esperou 2.951 ms pela resposta completa.](images/shot5.png)

*O cliente esperou 2.951 ms pela resposta completa.*

```bash
jq '.cases[1] | {status,ms,body,processing_ms}' run.json
```

![O cliente acrescenta processing_ms depois de consultar o DynamoDB.](images/aws8.png)

*O cliente acrescenta processing_ms depois de consultar o DynamoDB.*

![O protocolo recebido em 221 ms inclui o ID do EventBridge.](images/shot6.png)

*O protocolo recebido em 221 ms inclui o ID do EventBridge.*

Aqui, o 202 confirma o aceite. Para saber como ficou a triagem, consulte o resultado gravado depois. O cliente de teste usa suas permissões AWS para fazer leituras consistentes no DynamoDB. Um parceiro externo precisaria de uma API de consulta protegida ou de um callback.

```bash
jq '.cases[1].result' run.json
```

![O resultado traz o ID da chamada ao Bedrock.](images/aws9.png)

*O resultado traz o ID da chamada ao Bedrock.*

### 4. Diferencie reenvio de conflito

```bash
jq '.cases[2:4][] | {label,status,body}' run.json
```

![A função compara o hash do corpo recebido com o que já existe para aquele ID.](images/aws10.png)

*A função compara o hash do corpo recebido com o que já existe para aquele ID.*

![Mesmo ID e mesmos bytes. A função devolve o estado registrado.](images/shot7.png)

*Mesmo ID e mesmos bytes. A função devolve o estado registrado.*

![Trocar 850 por 999 com o mesmo ID gera um 409.](images/shot8.png)

*Trocar 850 por 999 com o mesmo ID gera um 409.*

Confira [receiver.py](receiver.py). A escrita condicional reserva o ID só depois da validação. Até mudar a formatação do JSON altera os bytes. Preserve a serialização nos reenvios. A janela de cinco minutos limita mensagens antigas. A reserva do ID dura enquanto o registro existir.

![Uma assinatura inválida interrompe o fluxo antes da gravação.](images/shot9.png)

*Uma assinatura inválida interrompe o fluxo antes da gravação.*

![Um motivo vazio falha na validação. O evento corrigido pode usar o mesmo ID.](images/shot10.png)

*Um motivo vazio falha na validação. O evento corrigido pode usar o mesmo ID.*

### 5. Interprete a rajada e a latência

O plano de uso tem metas de duas requisições por segundo, rajada de três e cota diária de 100. Dez threads enviam doze duplicatas. Nesta rodada, seis receberam 429. Esses limites são aproximados. Em produção, aplique espera exponencial com jitter e reutilize o ID do evento.

![Cada posição representa um envio na ordem do cliente.](images/shot11.png)

*Cada posição representa um envio na ordem do cliente.*

![Os três intervalos se sobrepõem.](images/shot12.png)

*Os três intervalos se sobrepõem.*

O tempo HTTP começa no cliente. O de processamento vai do registro de entrada até o timestamp da gravação final. A medição do modelo inclui preparação do SDK e interpretação da resposta. A primeira chamada síncrona pode incluir inicializações a frio. Uma dupla de chamadas mostra a diferença entre os contratos, mas não mede um ganho típico de desempenho.

### 6. Entenda a regra de triagem

Abra [worker.py](worker.py). Um valor a partir de 500 já leva o pedido para HIGH. O mesmo vale para uma mensagem negativa de um cliente Plus. Se a saída do modelo falhar na validação, a função marca REVIEW e encaminha o caso para análise. O código decide a prioridade e nunca executa a ação sugerida.

![Só o valor do pedido OP-1042 já justifica a prioridade alta.](images/shot13.png)

*Só o valor do pedido OP-1042 já justifica a prioridade alta.*

![O pedido OP-1051 segue pela rota padrão.](images/shot14.png)

*O pedido OP-1051 segue pela rota padrão.*

### 7. Teste outro prompt e reverta a mudança

Execute uma vez depois dos testes. O script publica uma segunda versão da função e direciona a ela 10% do tráfego do alias live. As duas versões usam o mesmo modelo.

```bash
python3 -u lab.py canary
```

![O script restaura o alias no bloco finally.](images/aws4.png)

*O script restaura o alias no bloco finally.*

![Duas das quarenta sondagens chegaram à v2. Os pesos representam probabilidades.](images/shot19.png)

*Duas das quarenta sondagens chegaram à v2. Os pesos representam probabilidades.*

As sondagens terminam antes da inferência. Para comparar respostas reais, o script chama cada versão diretamente com a mesma reclamação e um novo ID. Observe como a instrução da segunda versão muda a redação.

![A versão 1 pede uma recomendação concisa.](images/shot20.png)

*A versão 1 pede uma recomendação concisa.*

![A versão 2 pede um verbo de ação e a descrição do problema.](images/shot21.png)

*A versão 2 pede um verbo de ação e a descrição do problema.*

![A última sondagem chega à v1. A reversão altera live e preserva $LATEST.](images/shot22.png)

*A última sondagem chega à v1. A reversão altera live e preserva $LATEST.*

### 8. Rastreie a execução e confirme a entrega

Execute audit. Se os logs ainda não aparecerem, repita esse comando após um minuto. Abra **Step Functions → State machines**, selecione a máquina orderpulse e localize o ID do evento na entrada de cada execução.

```bash
python3 -u lab.py audit
```

![Três fluxos, quatro classificações nos logs e um ID de alerta distinto.](images/aws5.png)

*Três fluxos, quatro classificações nos logs e um ID de alerta distinto.*

![O ramo HIGH inclui Notify.](images/shot15.png)

*O ramo HIGH inclui Notify.*

![O caso de preço pula Notify.](images/shot16.png)

*O caso de preço pula Notify.*

Localize o ID terminado em -retry na entrada e expanda Classify. A função passa de RECEIVED para RETRY e gera TransientLabError antes da inferência. O Step Functions aguarda dois segundos para tentar novamente. Uma segunda repetição aguardaria quatro segundos.

![Uma invocação falhou e o fluxo terminou com sucesso em 2.924 ms.](images/shot17.png)

*Uma invocação falhou e o fluxo terminou com sucesso em 2.924 ms.*

```bash
jq '.logs[] | {id,request,tokens}' run.json
jq '.alerts' run.json
```

![Compare o ID assíncrono com a mensagem no SQS e o ID da chamada ao Bedrock com o resultado salvo.](images/shot18.png)

*Compare o ID assíncrono com a mensagem no SQS e o ID da chamada ao Bedrock com o resultado salvo.*

O caminho síncrono não passa pelo SNS. As duas chamadas diretas às versões têm IDs próprios e ficam fora do filtro dos logs. A auditoria consulta a fila e lista IDs distintos da rodada. Um único ID na lista não comprova entrega única.

### 9. Explore sua execução offline

Gere as mesmas 22 telas interativas deste guia. No CloudShell, escolha **Actions → Download file**, cole o caminho exibido por realpath e abra o HTML baixado no navegador. Selecione uma seção à esquerda ou use Next. O painel usa os resultados salvos e não chama a AWS.

```bash
python3 dashboard.py run.json
realpath orderpulse.html
```

Para explorar o lab sem custo, clone o repositório localmente e execute **python3 dashboard.py** com Python 3.9 ou superior. O painel carrega [sample.json](sample.json) e dispensa o deploy.

### 10. Exclua a stack

```bash
python3 -u lab.py destroy
```

Aguarde DELETE_COMPLETE e confirme a stack em **CloudFormation → Stacks → Deleted**. A exclusão remove API, funções e versões, fila, tópico, barramento, fluxo, tabela, funções IAM e grupos de logs dedicados. Guarde o relatório se quiser consultá-lo e remova a cópia temporária do repositório.

## Diagnóstico e cuidados em produção

- **Falha no deploy** — execute python3 lab.py events antes de destroy. Confira as permissões e a conta. Se perder o arquivo de controle, exclua a stack orderpulse correspondente pelo CloudFormation.
- **403 inesperado na primeira chamada** — aguarde a propagação do plano de uso. Confira a associação da chave e o relógio. O INVALID_SIGNATURE posterior é intencional.
- **202 sem resultado** — confira eventos correspondentes à regra, falhas de invocação, histórico do fluxo e logs da função. O aceite não garante que o processamento terminou.

O registro de entrada e a publicação são gravações separadas. Uma interrupção entre elas pode deixar um item em RECEIVED. Uma falha depois que a função assume o evento pode deixá-lo em RUNNING. Em produção, considere uma caixa de saída transacional, reservas com expiração, fila de mensagens não entregues e reconciliação. Faça rotação do segredo, restrinja o acesso ao histórico e remova o campo retry de teste.

## Dicas para o exame e resumo

O EventBridge roteia eventos. O Step Functions controla a decisão e as novas tentativas. O plano de uso mede o consumo do cliente e o alias distribui o tráfego entre versões. Na loja, o protocolo permite que o cliente siga em frente enquanto o atendimento recebe a triagem separadamente.

[PutEvents](https://docs.aws.amazon.com/eventbridge/latest/userguide/eb-putevents.html) · [Usage plans](https://docs.aws.amazon.com/apigateway/latest/developerguide/api-gateway-api-usage-plans.html) · [Lambda aliases](https://docs.aws.amazon.com/lambda/latest/dg/configuring-alias-routing.html) · [Step Functions](https://docs.aws.amazon.com/step-functions/latest/dg/concepts-error-handling.html) · [Converse](https://docs.aws.amazon.com/bedrock/latest/APIReference/API_runtime_Converse.html)
