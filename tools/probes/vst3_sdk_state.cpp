// Isolated VST3 state/automation experiment; no host or user audio devices.
#include "public.sdk/source/vst/hosting/module.h"
#include "public.sdk/source/vst/hosting/hostclasses.h"
#include "public.sdk/source/common/memorystream.h"
#include "pluginterfaces/vst/ivstcomponent.h"
#include "pluginterfaces/vst/ivstaudioprocessor.h"
#include "pluginterfaces/vst/ivsteditcontroller.h"
#include "pluginterfaces/vst/ivstparameterchanges.h"
#include "pluginterfaces/vst/vstspeaker.h"
#include <algorithm>
#include <array>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <string>
#include <unistd.h>
#include <vector>

using namespace Steinberg;
using namespace Steinberg::Vst;
using namespace VST3;
using namespace VST3::Hosting;

// Fixed, stack-owned one-point automation input. The test never publishes it
// to any other thread and does not claim to implement a general VST3 host.
struct Point final : IParamValueQueue {
 ParamID id; ParamValue value;
 Point(ParamID i, ParamValue v):id(i),value(v) {}
 tresult PLUGIN_API queryInterface(const TUID iid, void** out) override {
  if (!out) return kInvalidArgument;
  if (FUnknownPrivate::iidEqual(iid, IParamValueQueue::iid) || FUnknownPrivate::iidEqual(iid, FUnknown::iid)) { *out=static_cast<IParamValueQueue*>(this); addRef(); return kResultOk; }
  *out=nullptr; return kNoInterface;
 }
 uint32 PLUGIN_API addRef() override { return 1; }
 uint32 PLUGIN_API release() override { return 1; }
 ParamID PLUGIN_API getParameterId() override { return id; }
 int32 PLUGIN_API getPointCount() override { return 1; }
 tresult PLUGIN_API getPoint(int32 index, int32& offset, ParamValue& v) override { if(index!=0) return kResultFalse; offset=0; v=value; return kResultTrue; }
 tresult PLUGIN_API addPoint(int32, ParamValue, int32&) override { return kNotImplemented; }
};
struct Changes final : IParameterChanges {
 Point point;
 Changes(ParamID id, ParamValue value):point(id,value) {}
 tresult PLUGIN_API queryInterface(const TUID iid, void** out) override {
  if (!out) return kInvalidArgument;
  if (FUnknownPrivate::iidEqual(iid, IParameterChanges::iid) || FUnknownPrivate::iidEqual(iid, FUnknown::iid)) { *out=static_cast<IParameterChanges*>(this); addRef(); return kResultOk; }
  *out=nullptr; return kNoInterface;
 }
 uint32 PLUGIN_API addRef() override { return 1; }
 uint32 PLUGIN_API release() override { return 1; }
 int32 PLUGIN_API getParameterCount() override { return 1; }
 IParamValueQueue* PLUGIN_API getParameterData(int32 index) override { return index==0 ? &point : nullptr; }
 IParamValueQueue* PLUGIN_API addParameterData(const ParamID&, int32&) override { return nullptr; }
};

struct Instance {
 IPtr<IComponent> component;
 IPtr<IEditController> controller;
 FUnknownPtr<IAudioProcessor> processor;
 bool componentInitialized=false,controllerInitialized=false,active=false,processing=false;
 ~Instance() { close(); }
 void close() {
  if (processing && processor) processor->setProcessing(false);
  if (active && component) component->setActive(false);
  processing=active=false;
  if (controllerInitialized && controller) controller->terminate();
  controllerInitialized=false;
  controller=nullptr; processor=nullptr;
  if (componentInitialized && component) component->terminate();
  componentInitialized=false;
  component=nullptr;
 }
 bool configure() {
  SpeakerArrangement in=SpeakerArr::kStereo, out=SpeakerArr::kStereo;
  if (processor->setBusArrangements(&in,1,&out,1)!=kResultOk) return false;
  if (component->activateBus(kAudio,kInput,0,true)!=kResultOk || component->activateBus(kAudio,kOutput,0,true)!=kResultOk) return false;
  ProcessSetup setup{kRealtime,kSample32,512,48000.0};
  return processor->setupProcessing(setup)==kResultOk;
 }
 bool start() {
  if (component->setActive(true)!=kResultOk) return false;
  active=true; auto result=processor->setProcessing(true);
  if (result!=kResultOk && result!=kNotImplemented) return false;
  processing=true; return true;
 }
 bool deactivate() {
  if (processing && processor) processor->setProcessing(false); processing=false;
  if (active && component && component->setActive(false)!=kResultOk) return false;
  active=false; return true;
 }
};

bool make_instance(Instance& instance, const PluginFactory& factory, const UID& id, IHostApplication* host) {
 std::fprintf(stderr,"instance: create component\n");
 instance.component=factory.createInstance<IComponent>(id);
 std::fprintf(stderr,"instance: initialize component\n");
 if (!instance.component || instance.component->initialize(host)!=kResultOk) return false;
 instance.componentInitialized=true;
 std::fprintf(stderr,"instance: processor and controller id\n");
 instance.processor=instance.component;
 if (!instance.processor) return false;
 TUID controllerId{};
 if (instance.component->getControllerClassId(controllerId)!=kResultOk) return false;
 std::fprintf(stderr,"instance: create controller\n");
 instance.controller=factory.createInstance<IEditController>(UID(controllerId));
 std::fprintf(stderr,"instance: initialize controller\n");
 if(!instance.controller || instance.controller->initialize(host)!=kResultOk) return false;
 instance.controllerInitialized=true;
 return true;
}

struct AudioResult { double input=0, output=0, diff=0; bool finite=true; };
AudioResult run_audio(Instance& instance, IParameterChanges* change) {
 std::array<float,512> l{},r{},ol{},orr{};
 Sample32* inputs[]={l.data(),r.data()}; Sample32* outputs[]={ol.data(),orr.data()};
 AudioBusBuffers in{},out{}; in.numChannels=out.numChannels=2; in.channelBuffers32=inputs; out.channelBuffers32=outputs;
 ProcessData data{}; data.processMode=kRealtime; data.symbolicSampleSize=kSample32; data.numSamples=512;
 data.numInputs=data.numOutputs=1; data.inputs=&in; data.outputs=&out;
 AudioResult result;
 for(int block=0;block<160;++block) {
  for(int i=0;i<512;++i) { auto pos=block*512+i; l[i]=.7f*std::sin(2*3.141592653589793*440*pos/48000.); r[i]=.7f*std::sin(2*3.141592653589793*660*pos/48000.); ol[i]=orr[i]=0; }
  in.silenceFlags=out.silenceFlags=0; data.inputParameterChanges=block==0 ? change : nullptr;
  if (instance.processor->process(data)!=kResultOk) { result.finite=false; return result; }
  if (block<80) continue; // allow bypass transitions and filter state to settle
  for(int i=0;i<512;++i) for(int channel=0;channel<2;++channel) {
   float x=channel?r[i]:l[i],y=channel?orr[i]:ol[i]; result.finite &= std::isfinite(y);
   result.input+=double(x)*x; result.output+=double(y)*y; result.diff+=double(y-x)*(y-x);
  }
 }
 return result;
}

int main(int argc,char** argv) {
 if(argc!=2 && (argc!=3 || (std::strcmp(argv[2],"--write-state") && std::strcmp(argv[2],"--read-state")))) return 2;
 const bool writeState=argc==3 && std::strcmp(argv[2],"--write-state")==0;
 const bool readState=argc==3 && std::strcmp(argv[2],"--read-state")==0;
 std::string error; auto module=Module::create(argv[1],error);
 if(!module) { std::fprintf(stderr,"module error: %s\n",error.c_str()); return 3; }
 auto& factory=module->getFactory(); auto wanted=UID::fromString(std::string("647370206B31732020202020756E7363"));
 if(!wanted) return 4;
 int matches=0; for(const auto& info:factory.classInfos()) if(info.category()==kVstAudioEffectClass && info.ID()==*wanted && info.name()=="Compressor Stereo") ++matches;
 if(matches!=1) return 5;
 auto host=owned(new HostApplication()); factory.setHostContext(host);
 Instance first;
 std::fprintf(stderr,"stage: first instance\n");
 if(!make_instance(first,factory,*wanted,host)) { std::fprintf(stderr,"component/controller creation failed\n"); return 6; }
 std::fprintf(stderr,"stage: parameters\n");
 ParamID bypass=0; int count=0;
 for(int i=0;i<first.controller->getParameterCount();++i) {
  ParameterInfo info{}; if(first.controller->getParameterInfo(i,info)==kResultOk && (info.flags & ParameterInfo::kIsBypass)) { bypass=info.id; ++count; }
 }
 if(count!=1) { std::fprintf(stderr,"bypass parameter count %d / total %d\n",count,first.controller->getParameterCount()); return 7; }
 std::fprintf(stderr,"stage: initial state\n");
 MemoryStream original;
 if(first.component->getState(&original)!=kResultOk || original.getSize()<=0) { std::fprintf(stderr,"initial state unavailable\n"); return 8; }
 if(!first.configure() || !first.start()) return 9;
 std::fprintf(stderr,"stage: bypass automation\n");
 Changes enable(bypass,1.0);
 if(first.controller->setParamNormalized(bypass,1.0)!=kResultOk) return 10;
 auto before=run_audio(first,&enable);
 std::fprintf(stderr,"stage: save changed state\n");
 if(!first.deactivate()) return 11;
 MemoryStream saved;
 if(first.component->getState(&saved)!=kResultOk || saved.getSize()<=0 || saved.getSize()>=65536) { std::fprintf(stderr,"changed state unavailable\n"); return 12; }
 MemoryStream savedController;
 auto controllerSaveResult=first.controller->getState(&savedController);
 if(controllerSaveResult!=kResultOk && controllerSaveResult!=kNotImplemented) return 12;
 constexpr auto statePath="/tmp/newsrs-vst3-state.bin";
 if(writeState) {
  auto* file=std::fopen(statePath,"wbx");
  if(!file) return 18;
  const auto size=static_cast<size_t>(saved.getSize());
  bool ok=std::fwrite(saved.getData(),1,size,file)==size && std::fflush(file)==0;
  ok=std::fclose(file)==0 && ok;
  if(!ok) return 18;
 }
 MemoryStream fromFile;
 if(readState) {
  auto* file=std::fopen(statePath,"rb");
  if(!file) return 19;
  std::array<char,65536> buffer{};
  auto size=std::fread(buffer.data(),1,buffer.size(),file);
  bool ok=size>0 && size<buffer.size() && std::feof(file) && !std::ferror(file);
  ok=std::fclose(file)==0 && ok;
  int32 written=0;
  if(!ok || fromFile.write(buffer.data(),static_cast<int32>(size),&written)!=kResultOk || written!=static_cast<int32>(size)) return 19;
 }
 first.close();
 Instance restored;
 std::fprintf(stderr,"stage: new instance\n");
 if(!make_instance(restored,factory,*wanted,host)) return 13;
 if(!restored.configure()) return 13;
 std::fprintf(stderr,"stage: set component state\n");
 IBStream* restoredState=readState ? static_cast<IBStream*>(&fromFile) : static_cast<IBStream*>(&saved);
 restoredState->seek(0,IBStream::kIBSeekSet,nullptr);
 auto componentResult=restored.component->setState(restoredState);
 std::fprintf(stderr,"stage: sync controller state\n");
 restoredState->seek(0,IBStream::kIBSeekSet,nullptr);
 auto controllerResult=restored.controller->setComponentState(restoredState);
 tresult controllerOwnRestore=kNotImplemented;
 if(controllerSaveResult==kResultOk) {
  savedController.seek(0,IBStream::kIBSeekSet,nullptr);
  controllerOwnRestore=restored.controller->setState(&savedController);
 }
 std::fprintf(stderr,"stage: restored processing\n");
 double restoredValue=restored.controller->getParamNormalized(bypass);
 if(componentResult!=kResultOk || controllerResult!=kResultOk ||
    (controllerSaveResult==kResultOk && controllerOwnRestore!=kResultOk) || !restored.start()) return 14;
 auto after=run_audio(restored,nullptr);
 std::fprintf(stderr,"stage: restore initial state\n");
 if(!restored.deactivate()) return 15;
 original.seek(0,IBStream::kIBSeekSet,nullptr);
 auto resetComponent=restored.component->setState(&original);
 original.seek(0,IBStream::kIBSeekSet,nullptr);
 auto resetController=restored.controller->setComponentState(&original);
 double resetValue=restored.controller->getParamNormalized(bypass);
 if(resetComponent!=kResultOk || resetController!=kResultOk || !restored.start()) return 16;
 auto reset=run_audio(restored,nullptr);
 std::fprintf(stderr,"stage: cleanup\n");
 restored.close(); factory.setHostContext(nullptr); host=nullptr; module.reset();
 std::printf("{\"process_id\":%ld,\"class_id\":\"647370206B31732020202020756E7363\",\"bypass_parameter\":%u,\"state_bytes\":%lld,\"state_written\":%s,\"restored_from_file\":%s,\"component_restore_result\":%d,\"controller_sync_result\":%d,\"controller_save_result\":%d,\"controller_state_bytes\":%lld,\"controller_restore_result\":%d,\"restored_value\":%.6f,\"reset_value\":%.6f,\"before_difference_energy\":%.8f,\"restored_difference_energy\":%.8f,\"reset_difference_energy\":%.8f,\"input_energy\":%.8f,\"finite\":%s}\n",(long)getpid(),bypass,(long long)saved.getSize(),writeState?"true":"false",readState?"true":"false",componentResult,controllerResult,controllerSaveResult,(long long)savedController.getSize(),controllerOwnRestore,restoredValue,resetValue,before.diff,after.diff,reset.diff,after.input,(before.finite&&after.finite&&reset.finite)?"true":"false");
 return before.finite&&after.finite&&reset.finite&&restoredValue>.99&&resetValue<.01&&before.diff<before.input*.001&&after.diff<after.input*.001&&reset.diff>reset.input*.001 ? 0 : 17;
}
