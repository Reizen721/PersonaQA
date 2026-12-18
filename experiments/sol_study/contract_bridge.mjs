// Actual ContractGuard verifier, with a restricted patch admission step.
import { readFile } from 'node:fs/promises';
import { pathToFileURL } from 'node:url';
import { resolve } from 'node:path';
const root=resolve('artifacts/sol-study/sources/ContractGuard');
const from=async p=>import(pathToFileURL(resolve(root,p)).href);
const {CONTRACTBENCH_CASES}=await from('benchmarks/contractbench/dataset.mjs');
const {inferSchemaMigrations,synthesizeDifferentialWitnesses}=await from('packages/core/dist/index.js');
const {verifyCegarWorkspace}=await from('packages/project/dist/index.js');
const ts=(await from('node_modules/typescript/lib/typescript.js')).default;
const chunks=[];
for await (const chunk of process.stdin) chunks.push(chunk);
const request=chunks.length?JSON.parse(Buffer.concat(chunks).toString('utf8')):{};
if(process.argv[2]==='list'){
  console.log(JSON.stringify(CONTRACTBENCH_CASES.map(c=>({id:c.id,baseline:c.baseline,candidate:c.candidate,
    callerFiles:c.callerFiles,testFiles:c.testFiles}))));
  process.exit(0);
}
const c=CONTRACTBENCH_CASES.find(x=>x.id===request.id);
if(!c)throw Error('unknown case');
const sourceFiles=new Map(c.callerFiles.map(f=>[f.path,f.content]));
const edits=request.edits??[];
const banned=new Set(['process','globalThis','require','eval','Function','WebSocket','XMLHttpRequest',
  'child_process','importScripts','Deno','Bun','__dirname','__filename','constructor','__proto__']);
function importsAndIdentifiers(content){
  const node=ts.createSourceFile('caller.ts',content,ts.ScriptTarget.Latest,true);
  const imports=new Set(),ids=new Set();
  let dynamic=false;
  function walk(n){
    if(ts.isImportDeclaration(n)||ts.isExportDeclaration(n)){
      if(n.moduleSpecifier&&ts.isStringLiteral(n.moduleSpecifier))imports.add(n.moduleSpecifier.text);
    }
    if(ts.isIdentifier(n))ids.add(n.text);
    if(ts.isCallExpression(n)&&n.expression.kind===ts.SyntaxKind.ImportKeyword)dynamic=true;
    ts.forEachChild(n,walk);
  }
  walk(node);return {imports,ids,dynamic};
}
const seen=new Set();
for(const edit of edits){
  const before=sourceFiles.get(edit.path);
  if(before===undefined||seen.has(edit.path)||typeof edit.content!=='string'||edit.content.length>25000){
    console.log(JSON.stringify({verified:false,admission:'invalid file edit'}));process.exit(0);
  }
  seen.add(edit.path);
  const a=importsAndIdentifiers(before),b=importsAndIdentifiers(edit.content);
  if(b.dynamic||[...b.imports].some(x=>!a.imports.has(x))||[...b.ids].some(x=>banned.has(x)&&!a.ids.has(x))){
    console.log(JSON.stringify({verified:false,admission:'unapproved import or runtime capability'}));process.exit(0);
  }
  sourceFiles.set(edit.path,edit.content);
}
const alignment=inferSchemaMigrations(c.baseline,c.candidate);
const witnessSuites=synthesizeDifferentialWitnesses(c.baseline,c.candidate,{alignment,seedBaselineResponses:c.seedBaselineResponses});
const input={baseline:c.baseline,candidate:c.candidate,callerFiles:c.callerFiles,testFiles:c.testFiles,probes:c.probes,
  seedBaselineResponses:c.seedBaselineResponses,alignment,witnessSuites,enableAdversarialFuzzing:true};
const result=await verifyCegarWorkspace(input,[...sourceFiles].map(([path,content])=>({path,content})));
console.log(JSON.stringify(result));
