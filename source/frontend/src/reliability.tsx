import {Alert,Tag,Table} from 'antd'
import {Chart} from './chart'
import {Panel} from './components'
type Step={low:number;high:number;n:number;rate:number}
type Trace={distance:number;verdict:string;history:Step[];candidate_id:string;selected_before_independent_audit:boolean}
type RecordV2={status:string;reach?:{interval:number[];target:number;down:boolean;source:string};risk:number;accepted_count:number;selection_trace:Trace[];generation_calls:number;seconds:number;candidates:{input_stress_validity:number;distance:number;verdict:string;candidate_id:string}[];baseline?:RecordV2}
const percent=(v:number)=> (100*v).toFixed(2)+'%'
const labels:Record<string,string>={unknown:'当前界限无法排除可行解，仍需搜索',unreachable:'目标在校准概率范围之外，搜索无法达到',constraint_infeasible:'当前字段约束下，模型输出无法达到目标',insufficient_evidence:'统计证据不足，经验候选仅供检查',certified:'首选候选通过指定扰动下的统计筛选',timeout:'计算时间已用完，不能断言无解',search_exhausted:'预算内未找到候选，不能断言无解'}
export function Reliability({value}:{value:unknown}){
 const r=value as RecordV2, proof=r?.reach
 if(!proof)return null
 const [l,h]=proof.interval
 const trace=r.selection_trace.filter(t=>t.history?.length)
 const top=trace.find(t=>t.selected_before_independent_audit&&t.candidate_id===r.candidates[0]?.candidate_id)||trace[0]
 const grid={left:55,right:22,bottom:35,top:28}
 const first=r.candidates[0]
 return <Panel title="V2 · 可达性与可靠性" subtitle="当前保存的计算结果 · 修改条件后请重新生成">
 <Alert showIcon type={r.status==='certified'?'success':'info'} message={labels[r.status]||r.status} description={'目标 '+(proof.down?'≤ ':'≥ ')+percent(proof.target)+'　保守范围 '+percent(l)+' – '+percent(h)+'　依据 '+proof.source}/>
 <div style={{padding:'18px 8px 10px'}} aria-label="概率范围与目标">
 <div style={{height:12,background:'#e6ecef',borderRadius:8,position:'relative'}}>
 <div style={{position:'absolute',left:l*100+'%',width:(h-l)*100+'%',height:12,background:'#15847c',borderRadius:8}}/>
 <div style={{position:'absolute',left:Math.max(0,Math.min(100,proof.target*100))+'%',width:3,height:24,top:-6,background:'#c96324'}}/></div>
 <small>0%　绿色为保守输出范围，橙线为目标（越界时贴边）　100%</small></div>
 {r.baseline&&<Table size="small" pagination={false} scroll={{x:410}} rowKey="name" dataSource={[r.baseline,r].map((o,i)=>({name:i?'V2':'C5',calls:o.generation_calls,seconds:o.seconds.toFixed(2),distance:o.candidates[0]?.distance.toFixed(3)??'—',rate:o.candidates.length?percent(o.candidates[0].input_stress_validity):'无候选'}))} columns={['方法','生成调用','秒','距离','压力有效率'].map((title,i)=>({title,dataIndex:['name','calls','seconds','distance','rate'][i]}))}/>}
 {trace.length>0&&<>
 <p>达到目标 {r.accepted_count} → 入围 {r.selection_trace.length} → 已抽样 {trace.length} → 通过 {trace.filter(t=>t.verdict==='pass').length} → 返回 {r.candidates.length}</p>
 <Chart label="修改距离与扰动通过率" hint="横轴越靠左，改动越小。纵轴越高，筛选时通过率越高。绿色点通过置信下界筛选。" height={235} option={{grid,tooltip:{},xAxis:{type:'value'},yAxis:{type:'value',min:0,max:100,axisLabel:{formatter:'{value}%'}},series:[{type:'scatter',symbolSize:11,data:trace.map(t=>({value:[+t.distance.toFixed(4),+(100*t.history[t.history.length-1].rate).toFixed(2)],itemStyle:{color:t.verdict==='pass'?'#15847c':'#cd722e'}}))}]}}/>
 <Chart label={first?'首选候选 · 分阶段统计界限':'样本轨迹'} hint="横轴为累计样本量。上下界已校正多候选与多轮查看。虚线是最低有效率要求。" height={235} option={{grid,tooltip:{trigger:'axis'},legend:{data:['下界','上界','实测']},xAxis:{type:'category',data:top.history.map(s=>String(s.n))},yAxis:{type:'value',min:0,max:100},series:(['low','high','rate'] as const).map((k,i)=>({name:['下界','上界','实测'][i],type:'line' as const,data:top.history.map(s=>+(100*s[k]).toFixed(2)),markLine:i?undefined:{symbol:'none',label:{show:false},data:[{yAxis:100*(1-r.risk)}]}}))}}/>
 <Tag color="blue">最低有效率 {percent(1-r.risk)}</Tag>每次搜索的同时置信水平至少 95%。仅针对指定输入噪声，独立审计不参与筛选。
 </>}
 </Panel>
}
