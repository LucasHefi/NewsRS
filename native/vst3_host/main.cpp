// A bounded stereo VST3 processor. Run only in an isolated child.
// The VST3 SDK is a build-time dependency and is not bundled here.
#include "public.sdk/source/vst/hosting/module.h"
#include "public.sdk/source/vst/hosting/hostclasses.h"
#include "pluginterfaces/vst/ivstcomponent.h"
#include "pluginterfaces/vst/ivstaudioprocessor.h"
#include "pluginterfaces/vst/ivsteditcontroller.h"
#include "pluginterfaces/vst/ivstparameterchanges.h"
#include "pluginterfaces/base/ibstream.h"
#include "pluginterfaces/vst/vstspeaker.h"
#include "public.sdk/source/vst/utility/stringconvert.h"
#include <array>
#include <cerrno>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <algorithm>
#include <memory>
#include <vector>
#include <string>
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#else
#include <unistd.h>
#endif

using namespace Steinberg;
using namespace Steinberg::Vst;
using namespace VST3;
using namespace VST3::Hosting;

#if !defined(_WIN32) && __BYTE_ORDER__ != __ORDER_LITTLE_ENDIAN__
#error This version of the protocol requires a little-endian host.
#endif
static_assert(sizeof(float) == 4, "The protocol requires 32-bit floats.");
constexpr int32 maxParameterMetadata = 1024;

static bool read_exact(void* data, size_t size) {
 auto* p=static_cast<unsigned char*>(data);
 while(size) {
#ifdef _WIN32
  auto n=::_read(0,p,static_cast<unsigned int>(std::min(size,static_cast<size_t>(0x7fffffff))));
#else
  auto n=::read(STDIN_FILENO,p,size);
#endif
  if(n<0 && errno==EINTR) continue;
  if(n<=0) return false;
  p+=n;size-=static_cast<size_t>(n);
 }
 return true;
}
static bool write_exact(const void* data, size_t size) {
 auto* p=static_cast<const unsigned char*>(data);
 while(size) {
#ifdef _WIN32
  auto n=::_write(1,p,static_cast<unsigned int>(std::min(size,static_cast<size_t>(0x7fffffff))));
#else
  auto n=::write(STDOUT_FILENO,p,size);
#endif
  if(n<0 && errno==EINTR) continue;
  if(n<=0) return false;
  p+=n;size-=static_cast<size_t>(n);
 }
 return true;
}
static bool write_text(const std::string& value) {
 if(value.size()>1024) return false;
 auto size=static_cast<uint32_t>(value.size());
 return write_exact(&size,sizeof(size)) && write_exact(value.data(),value.size());
}
struct ComponentGuard {
 IComponent* component=nullptr;
 IAudioProcessor* processor=nullptr;
 IEditController* controller=nullptr;
 bool controllerInitialized=false;
 bool active=false, processing=false;
 ~ComponentGuard() {
  if(processing && processor) processor->setProcessing(false);
  if(active && component) component->setActive(false);
  if(controllerInitialized && controller) controller->terminate();
  if(component) component->terminate();
 }
};

struct Point final : IParamValueQueue {
 ParamID id=0; ParamValue value=0;
 tresult PLUGIN_API queryInterface(const TUID iid, void** out) override {
  if(!out)return kInvalidArgument;
  if(FUnknownPrivate::iidEqual(iid,IParamValueQueue::iid)||FUnknownPrivate::iidEqual(iid,FUnknown::iid)) { *out=static_cast<IParamValueQueue*>(this); addRef(); return kResultOk; }
  *out=nullptr;return kNoInterface;
 }
 uint32 PLUGIN_API addRef() override { return 1; }
 uint32 PLUGIN_API release() override { return 1; }
 ParamID PLUGIN_API getParameterId() override { return id; }
 int32 PLUGIN_API getPointCount() override { return 1; }
 tresult PLUGIN_API getPoint(int32 index,int32& offset,ParamValue& v) override { if(index!=0)return kResultFalse;offset=0;v=value;return kResultTrue; }
 tresult PLUGIN_API addPoint(int32,ParamValue,int32&) override { return kNotImplemented; }
};
struct Changes final : IParameterChanges {
 std::array<Point,128> points{}; int32 count=0;
 tresult PLUGIN_API queryInterface(const TUID iid,void** out) override {
  if(!out)return kInvalidArgument;
  if(FUnknownPrivate::iidEqual(iid,IParameterChanges::iid)||FUnknownPrivate::iidEqual(iid,FUnknown::iid)) { *out=static_cast<IParameterChanges*>(this);addRef();return kResultOk; }
  *out=nullptr;return kNoInterface;
 }
 uint32 PLUGIN_API addRef() override { return 1; }
 uint32 PLUGIN_API release() override { return 1; }
 int32 PLUGIN_API getParameterCount() override { return count; }
 IParamValueQueue* PLUGIN_API getParameterData(int32 index) override { return index>=0 && index<count ? &points[index] : nullptr; }
 IParamValueQueue* PLUGIN_API addParameterData(const ParamID&,int32&) override { return nullptr; }
};

// Keep a separate controller's initial values in sync without accepting an
// unbounded plugin state blob. This stream never leaves the isolated process.
struct BoundedState final : IBStream {
 static constexpr int64 limit=16*1024*1024;
 std::vector<unsigned char> bytes; int64 position=0; bool rejected=false;
 tresult PLUGIN_API queryInterface(const TUID iid,void** out) override {
  if(!out)return kInvalidArgument;
  if(FUnknownPrivate::iidEqual(iid,IBStream::iid)||FUnknownPrivate::iidEqual(iid,FUnknown::iid)) { *out=static_cast<IBStream*>(this);addRef();return kResultOk; }
  *out=nullptr;return kNoInterface;
 }
 uint32 PLUGIN_API addRef() override { return 1; }
 uint32 PLUGIN_API release() override { return 1; }
 tresult PLUGIN_API read(void* buffer,int32 count,int32* actual) override {
  if(actual)*actual=0;
  if(!buffer || count<0 || position<0 || position>limit) { rejected=true;return kInvalidArgument; }
  const auto n=std::min<int64>(count,std::max<int64>(0,static_cast<int64>(bytes.size())-position));
  if(n)std::memcpy(buffer,bytes.data()+position,static_cast<size_t>(n));
  position+=n;if(actual)*actual=static_cast<int32>(n);return kResultOk;
 }
 tresult PLUGIN_API write(void* buffer,int32 count,int32* actual) override {
  if(actual)*actual=0;
  if(!buffer || count<0 || position<0 || position>limit || count>limit-position) { rejected=true;return kInvalidArgument; }
  const auto end=position+count;
  try { if(end>static_cast<int64>(bytes.size()))bytes.resize(static_cast<size_t>(end)); }
  catch(...) { rejected=true;return kOutOfMemory; }
  if(count)std::memcpy(bytes.data()+position,buffer,static_cast<size_t>(count));
  position=end;if(actual)*actual=count;return kResultOk;
 }
 tresult PLUGIN_API seek(int64 offset,int32 mode,int64* actual) override {
  const int64 base=mode==kIBSeekSet ? 0 : mode==kIBSeekCur ? position : mode==kIBSeekEnd ? static_cast<int64>(bytes.size()) : -1;
  if(base<0 || offset < -base || offset > limit-base) { rejected=true;return kInvalidArgument; }
  position=base+offset;if(actual)*actual=position;return kResultOk;
 }
 tresult PLUGIN_API tell(int64* actual) override { if(!actual)return kInvalidArgument;*actual=position;return kResultOk; }
};

int main(int argc, char** argv) {
#ifdef _WIN32
 if(_setmode(0,_O_BINARY)==-1 || _setmode(1,_O_BINARY)==-1) return 2;
#endif
 if(argc!=3) return 2;
 const bool listing=std::strcmp(argv[2],"--list")==0;
 const std::string mode=argv[2];
 const bool parameters=mode.rfind("--parameters=",0)==0;
 const bool realtime=mode.rfind("--realtime=",0)==0 || mode.rfind("--realtime-configured=",0)==0;
 const bool configured=mode.rfind("--configured=",0)==0 || mode.rfind("--realtime-configured=",0)==0;
 const std::string classId=(parameters || configured || realtime ? mode.substr(mode.find('=')+1) : mode);
 if(!listing && classId.size()!=32) return 2;
 std::string error;
 auto module=Module::create(argv[1],error);
 if(!module) { std::fprintf(stderr,"VST3 module could not be loaded: %s\n",error.c_str()); return 3; }
 auto& factory=module->getFactory();
 if(listing) {
  if(factory.classCount()>512) return 19;
  const auto classes=factory.classInfos();
  uint32_t count=0;
  for(const auto& entry:classes) if(entry.category()==kVstAudioEffectClass) ++count;
  if(count>512) return 19;
  constexpr std::array<char,8> listMagic={'N','R','S','V','3','L',1,0};
  if(!write_exact(listMagic.data(),listMagic.size()) || !write_exact(&count,sizeof(count))) return 20;
  for(const auto& entry:classes) {
   if(entry.category()!=kVstAudioEffectClass) continue;
   auto id=entry.ID().toString();
   if(id.size()!=32 || !write_exact(id.data(),id.size()) || !write_text(entry.name()) ||
      !write_text(entry.vendor()) || !write_text(entry.version())) return 21;
  }
  return 0;
 }
 auto wanted=UID::fromString(classId);
 if(!wanted) return 2;
 int matches=0;
 for(const auto& entry:factory.classInfos())
  if(entry.category()==kVstAudioEffectClass && entry.ID()==*wanted) ++matches;
 if(matches!=1) { std::fprintf(stderr,"VST3 class not uniquely available.\n");return 4; }
 auto host=owned(new HostApplication());
 factory.setHostContext(host);
 auto component=factory.createInstance<IComponent>(*wanted);
 if(!component || component->initialize(host)!=kResultOk) return 5;
 FUnknownPtr<IAudioProcessor> processor(component);
 IPtr<IEditController> controller;
 FUnknownPtr<IEditController> combined;
 ComponentGuard guard{component,processor};
 if(parameters || configured) {
  combined=component;
  if(combined) controller=combined;
  else {
   TUID controllerId{};
   if(component->getControllerClassId(controllerId)!=kResultOk) return 24;
   controller=factory.createInstance<IEditController>(UID(controllerId));
   if(!controller || controller->initialize(host)!=kResultOk) return 24;
   guard.controller=controller;guard.controllerInitialized=true;
   BoundedState state;
   if(component->getState(&state)!=kResultOk || state.rejected || state.seek(0,IBStream::kIBSeekSet,nullptr)!=kResultOk ||
      controller->setComponentState(&state)!=kResultOk || state.rejected) return 30;
  }
 }
 if(parameters) {
  const int32 count=controller->getParameterCount();
  if(count<0 || count>maxParameterMetadata) return 25;
  constexpr std::array<char,8> paramMagic={'N','R','S','V','3','P',1,0};
  const uint32 size=static_cast<uint32>(count);
  if(!write_exact(paramMagic.data(),paramMagic.size()) || !write_exact(&size,sizeof(size))) return 26;
  std::vector<ParamID> seen;
  for(int32 i=0;i<count;++i) {
   ParameterInfo info{};
   if(controller->getParameterInfo(i,info)!=kResultOk || info.stepCount<0 || info.stepCount>1000000 ||
      !std::isfinite(info.defaultNormalizedValue) || info.defaultNormalizedValue<0 || info.defaultNormalizedValue>1 ||
      std::find(seen.begin(),seen.end(),info.id)!=seen.end()) return 27;
   seen.push_back(info.id);
   const ParamValue current=controller->getParamNormalized(info.id);
   if(!std::isfinite(current) || current<0 || current>1) return 27;
   try {
    const auto title=Steinberg::Vst::StringConvert::convert(info.title,128),units=Steinberg::Vst::StringConvert::convert(info.units,128);
    if(title.empty() || !write_exact(&info.id,sizeof(info.id)) || !write_exact(&info.stepCount,sizeof(info.stepCount)) ||
       !write_exact(&info.flags,sizeof(info.flags)) || !write_exact(&info.defaultNormalizedValue,sizeof(info.defaultNormalizedValue)) ||
       !write_exact(&current,sizeof(current)) || !write_text(title) || !write_text(units)) return 28;
   } catch(...) { return 28; }
  }
  return 0;
 }
 if(!processor || component->getBusCount(kAudio,kInput)!=1 || component->getBusCount(kAudio,kOutput)!=1) return 6;
 SpeakerArrangement inputArrangement=SpeakerArr::kStereo,outputArrangement=SpeakerArr::kStereo;
 if(processor->setBusArrangements(&inputArrangement,1,&outputArrangement,1)!=kResultOk) return 7;
 BusInfo inputInfo{},outputInfo{};
 if(component->getBusInfo(kAudio,kInput,0,inputInfo)!=kResultOk || component->getBusInfo(kAudio,kOutput,0,outputInfo)!=kResultOk ||
    inputInfo.channelCount!=2 || outputInfo.channelCount!=2) return 8;
 if(component->activateBus(kAudio,kInput,0,true)!=kResultOk || component->activateBus(kAudio,kOutput,0,true)!=kResultOk) return 9;
 const auto processMode=realtime ? kRealtime : kOffline;
 ProcessSetup setup{processMode,kSample32,512,48000.0};
 if(processor->setupProcessing(setup)!=kResultOk || component->setActive(true)!=kResultOk) return 10;
 guard.active=true;
 auto result=processor->setProcessing(true);
 if(result!=kResultOk && result!=kNotImplemented) return 11;
 guard.processing=true;
 const uint32_t latency=processor->getLatencySamples();
 // Bound declared effect latency to ten seconds at 48 kHz.
 if(latency>480000) return 22;
 const std::array<char,8> magic={'N','R','S','V','3',static_cast<char>(realtime ? (configured ? 5 : 4) : (configured ? 3 : 2)),0,0};
 if(!write_exact(magic.data(),magic.size()) || !write_exact(&latency,sizeof(latency))) return 12;
 Changes changes;
 if(configured) {
  uint32 count=0;if(!read_exact(&count,sizeof(count)) || count>changes.points.size()) return 29;
  const int32 available=controller->getParameterCount();if(available<0 || available>maxParameterMetadata) return 25;
  for(uint32 i=0;i<count;++i) {
   auto& point=changes.points[i];
   if(!read_exact(&point.id,sizeof(point.id)) || !read_exact(&point.value,sizeof(point.value)) ||
      !std::isfinite(point.value) || point.value<0 || point.value>1) return 29;
   for(uint32 j=0;j<i;++j)if(changes.points[j].id==point.id)return 29;
   bool found=false;
   for(int32 j=0;j<available;++j) {
    ParameterInfo info{};if(controller->getParameterInfo(j,info)!=kResultOk)return 27;
    if(info.id!=point.id)continue;
    if(found || (info.flags & (ParameterInfo::kIsReadOnly|ParameterInfo::kIsHidden|ParameterInfo::kIsProgramChange)) ||
       !(info.flags & ParameterInfo::kCanAutomate)) return 29;
    if(info.stepCount<0 || info.stepCount>1000000 || (info.stepCount>0 &&
       std::abs(point.value*info.stepCount-std::round(point.value*info.stepCount))>1e-7)) return 29;
    found=true;
   }
   if(!found || controller->setParamNormalized(point.id,point.value)!=kResultOk)return 29;
   const auto accepted=controller->getParamNormalized(point.id);
   if(!std::isfinite(accepted) || std::abs(accepted-point.value)>1e-6)return 29;
  }
  changes.count=static_cast<int32>(count);
  if(!write_exact(&count,sizeof(count)))return 29;
 }
 std::array<float,1024> interleaved{};
 std::array<float,512> left{},right{},outLeft{},outRight{};
 Sample32* inputs[]={left.data(),right.data()};
 Sample32* outputs[]={outLeft.data(),outRight.data()};
 AudioBusBuffers in{},out{};
 in.numChannels=out.numChannels=2;in.channelBuffers32=inputs;out.channelBuffers32=outputs;
 ProcessData block{};block.processMode=processMode;block.symbolicSampleSize=kSample32;
 block.numInputs=block.numOutputs=1;block.inputs=&in;block.outputs=&out;
 bool firstBlock=true;
 for(;;) {
  uint32_t count=0;
  if(!read_exact(&count,sizeof(count))) return 13;
  if(count==0) return 0;
  if(count>512 || !read_exact(interleaved.data(),count*2*sizeof(float))) return 14;
  for(uint32_t i=0;i<count;++i) {
   left[i]=interleaved[i*2];right[i]=interleaved[i*2+1];outLeft[i]=outRight[i]=0;
   if(!std::isfinite(left[i]) || !std::isfinite(right[i])) return 15;
  }
  in.silenceFlags=out.silenceFlags=0;block.numSamples=static_cast<int32>(count);
  block.inputParameterChanges=firstBlock && changes.count ? &changes : nullptr;
  if(processor->getLatencySamples()!=latency) return 23;
  if(processor->process(block)!=kResultOk) return 16;
  firstBlock=false;
  if(processor->getLatencySamples()!=latency) return 23;
  for(uint32_t i=0;i<count;++i) {
   if(!std::isfinite(outLeft[i]) || !std::isfinite(outRight[i])) return 17;
   interleaved[i*2]=outLeft[i];interleaved[i*2+1]=outRight[i];
  }
  if(!write_exact(&count,sizeof(count)) || !write_exact(interleaved.data(),count*2*sizeof(float))) return 18;
 }
}
