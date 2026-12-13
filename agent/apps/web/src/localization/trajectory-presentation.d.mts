export function createTrajectoryPresentation(client:import('./index.mjs').LocalizationClient,text?:(key:string,params?:Record<string,string|number>)=>string):{
 t:(key:string,params?:Record<string,string|number>)=>string;
 number:(value:number)=>string;
 duration:(value:number,precision?:number)=>string;
 durationTitle:(value?:number|null)=>string;
 label:(value:string)=>string;
 state:(value:string)=>string;
 tools:(legacy:Record<string,string>)=>Record<string,string>;
 error:(key:string,params?:Record<string,string|number>,original?:Error)=>Error;
 resolve:(value:unknown)=>string;
};
