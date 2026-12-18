// Exercise the project's own openai-chat CEGAR provider against the requested model.
import { readFile, mkdir, writeFile } from 'node:fs/promises';
import { pathToFileURL } from 'node:url';
import { resolve } from 'node:path';
import { createHash } from 'node:crypto';
const root=resolve('artifacts/sol-study/sources/ContractGuard');
const out=resolve('artifacts/sol-study/contractguard-native-sol');
await mkdir(out);
const key=(await readFile(process.argv[2],'utf8')).replace(/^﻿/,'').trim();
const {CONTRACTBENCH_CASES}=await import(pathToFileURL(resolve(root,'benchmarks/contractbench/dataset.mjs')).href);
const {runCegarMigration}=await import(pathToFileURL(resolve(root,'apps/api/dist/cegar/engine.js')).href);
const config={schemaVersion:1,enabled:true,activeProfile:'sol',allowRequestProfileOverride:false,
  defaults:{timeoutMs:60000,maxChanges:40,maxOutputTokens:8192,maxResponseBytes:300000},
  profiles:[{id:'sol',enabled:true,displayName:'OpenAI GPT-6.2 Sol',provider:'openai',adapter:'openai-chat',
    baseUrl:'https://api.openai.com/v1',model:'gpt-6.2-sol',auth:{type:'bearer',secretEnv:'CG_SOL_KEY'},
    capabilities:{structuredOutput:'json-schema',thinkingControl:'none',tokenLimitParameter:'max_completion_tokens'},
    dataBoundary:'Public ContractBench synthetic contracts and caller files only.'}]};
const results=[];
for(const id of ['CB-03','CB-08','CB-13','CB-20']){
  const c=CONTRACTBENCH_CASES.find(x=>x.id===id);
  const logs=[];
  const aiFetch=async (url,init)=>{
    if(String(url)!=='https://api.openai.com/v1/chat/completions')throw Error('unexpected endpoint');
    const body=JSON.parse(init.body);
    body.reasoning_effort='high';
    const record={model:body.model,request_hash:createHash('sha256').update(JSON.stringify(body)).digest('hex')};
    try{
      const response=await fetch(url,{...init,body:JSON.stringify(body)});
      const value=await response.clone().json();
      record.http_status=response.status;record.response_model=value.model??null;record.usage=value.usage??null;
      record.error_code=value.error?.code??null;return response;
    } catch(error){record.error=error.name;throw error;}
    finally{logs.push(record);}
  };
  let result;
  try{
    result=await runCegarMigration({title:'local public benchmark',mode:'llm',maxRounds:4,enableAdversarialFuzzing:true,
       baseline:c.baseline,candidate:c.candidate,callerFiles:c.callerFiles,testFiles:c.testFiles,
       probes:c.probes,seedBaselineResponses:c.seedBaselineResponses},
       {aiRuntimeConfig:config,aiEnvironment:{CG_SOL_KEY:key},aiFetch});
  } catch(error){result={error:error.code||error.name,message:String(error.message).slice(0,240)};}
  await writeFile(resolve(out,id+'.json'),JSON.stringify({id,result,logs},null,2),'utf8');
  results.push({id,patch_status:result.patchStatus??null,release_gate:result.releaseGate??null,
    llm_calls:result.llmCalls??0,attempts:logs.length,error:result.error??null});
  console.log(id,results.at(-1));
}
await writeFile(resolve(out,'summary.json'),JSON.stringify(results,null,2),'utf8');
