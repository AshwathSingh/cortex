import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { GraphCanvas } from "./graph-canvas";
import type { GraphEdge, GraphNode } from "@/lib/api-types";
import { GraphSimulation } from "@/lib/graph-layout";

const nodes: GraphNode[] = [
  {key:'PullRequest:1',id:1,type:'PullRequest',title:'First',url:null,state:null,repo:null,number:1},
  {key:'Issue:2',id:2,type:'Issue',title:'Second',url:null,state:null,repo:null,number:2},
  {key:'Issue:3',id:3,type:'Issue',title:'Unrelated',url:null,state:null,repo:null,number:3},
];
const agent: GraphEdge={source:nodes[0].key,target:nodes[1].key,type:'AGENT_RELATIONSHIP',origin:'agent'};
const manual: GraphEdge={source:nodes[1].key,target:nodes[2].key,type:'MANUAL_RELATIONSHIP',origin:'manual'};
const edges=[agent,manual];
let ctx: Record<string, ReturnType<typeof vi.fn>>;
beforeEach(()=>{
  ctx=Object.fromEntries(['clearRect','beginPath','moveTo','lineTo','stroke','arc','rect','closePath','fill','fillText','setTransform','save','restore','translate','scale','setLineDash'].map(name=>[name,vi.fn()]));
  ctx.measureText=vi.fn((text:string)=>({width:text.length*6}));
  vi.spyOn(HTMLCanvasElement.prototype,'getContext').mockReturnValue(ctx as unknown as CanvasRenderingContext2D);
  vi.spyOn(HTMLElement.prototype,'getBoundingClientRect').mockReturnValue({width:800,height:500,top:0,left:0,right:800,bottom:500,x:0,y:0,toJSON:()=>({})} as DOMRect);
  vi.stubGlobal('requestAnimationFrame',vi.fn().mockReturnValue(1));vi.stubGlobal('cancelAnimationFrame',vi.fn());
  vi.stubGlobal('ResizeObserver',class{observe(){}disconnect(){}});
});
afterEach(()=>{vi.restoreAllMocks();vi.unstubAllGlobals();});

describe('focused graph connection previews',()=>{
  it('hides detected edges without hiding manual connections',()=>{
    const view=render(<GraphCanvas nodes={nodes} edges={edges} hideAgentEdges />);
    expect(ctx.setLineDash).not.toHaveBeenCalledWith([6,4]);
    expect(screen.getByRole('img')).toHaveAccessibleName('Knowledge graph: 3 nodes, 1 connections');
    view.rerender(<GraphCanvas nodes={nodes} edges={edges} hideAgentEdges={false} />);
    expect(ctx.setLineDash).toHaveBeenCalledWith([6,4]);
    expect(HTMLCanvasElement.prototype.getContext).toHaveBeenCalledTimes(1);
  });

  it('draws only the selected preview and labels only its endpoints without rebuilding the layout',()=>{
    const view=render(<GraphCanvas nodes={nodes} edges={edges} hideAgentEdges />);
    ctx.setLineDash.mockClear();ctx.fillText.mockClear();
    view.rerender(<GraphCanvas nodes={nodes} edges={edges} hideAgentEdges connectionPreview={{source:nodes[0].key,target:nodes[1].key,relationshipType:'IMPLEMENTS'}} />);
    expect(ctx.setLineDash).toHaveBeenCalledWith([7,4]);
    expect(ctx.setLineDash).not.toHaveBeenCalledWith([6,4]);
    expect(ctx.fillText.mock.calls.map(([text])=>text)).toEqual(expect.arrayContaining(['First','Second']));
    expect(ctx.fillText.mock.calls.some(([text])=>text==='Unrelated')).toBe(false);
    expect(screen.getByText('Suggested link preview · not yet approved')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button',{name:'Focus pair'}));
    ctx.fillText.mockClear();
    view.rerender(<GraphCanvas nodes={nodes} edges={edges} hideAgentEdges />);
    expect(ctx.fillText.mock.calls.some(([text])=>text==='Unrelated')).toBe(true);
    expect(HTMLCanvasElement.prototype.getContext).toHaveBeenCalledTimes(1);
  });

  it('does not allow selection of a hidden agent edge',()=>{
    const pair=nodes.slice(0,2);const onSelectionChange=vi.fn();
    const simulation=new GraphSimulation(pair.map(node=>({key:node.key,radius:11,charge:1})),[agent],{width:800,height:500});
    const a=simulation.nodeAt(agent.source)!;const b=simulation.nodeAt(agent.target)!;
    render(<GraphCanvas nodes={pair} edges={[agent]} hideAgentEdges onSelectionChange={onSelectionChange} />);
    fireEvent.click(screen.getByRole('img'),{clientX:(a.x+b.x)/2,clientY:(a.y+b.y)/2});
    expect(onSelectionChange).toHaveBeenLastCalledWith(null);
  });
});
