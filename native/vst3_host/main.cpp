// A bounded offline stereo VST3 processor. Run only in an isolated child.
// The VST3 SDK is a build-time dependency and is not bundled here.
#include "public.sdk/source/vst/hosting/module.h"
#include "public.sdk/source/vst/hosting/hostclasses.h"
#include "pluginterfaces/vst/ivstcomponent.h"
#include "pluginterfaces/vst/ivstaudioprocessor.h"
#include "pluginterfaces/vst/vstspeaker.h"
#include <array>
#include <cerrno>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <string>
#include <unistd.h>

using namespace Steinberg;
using namespace Steinberg::Vst;
using namespace VST3;
using namespace VST3::Hosting;

#if __BYTE_ORDER__ != __ORDER_LITTLE_ENDIAN__
#error This version of the protocol requires a little-endian host.
#endif
static_assert(sizeof(float) == 4, "The protocol requires 32-bit floats.");

static bool read_exact(void* data, size_t size) {
 auto* p=static_cast<unsigned char*>(data);
 while(size) {
  auto n=::read(STDIN_FILENO,p,size);
  if(n<0 && errno==EINTR) continue;
  if(n<=0) return false;
  p+=n;size-=static_cast<size_t>(n);
 }
 return true;
}
static bool write_exact(const void* data, size_t size) {
 auto* p=static_cast<const unsigned char*>(data);
 while(size) {
  auto n=::write(STDOUT_FILENO,p,size);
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
 bool active=false, processing=false;
 ~ComponentGuard() {
  if(processing && processor) processor->setProcessing(false);
  if(active && component) component->setActive(false);
  if(component) component->terminate();
 }
};

int main(int argc, char** argv) {
 if(argc!=3) return 2;
 const bool listing=std::strcmp(argv[2],"--list")==0;
 if(!listing && std::strlen(argv[2])!=32) return 2;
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
 auto wanted=UID::fromString(std::string(argv[2]));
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
 ComponentGuard guard{component,processor};
 if(!processor || component->getBusCount(kAudio,kInput)!=1 || component->getBusCount(kAudio,kOutput)!=1) return 6;
 SpeakerArrangement inputArrangement=SpeakerArr::kStereo,outputArrangement=SpeakerArr::kStereo;
 if(processor->setBusArrangements(&inputArrangement,1,&outputArrangement,1)!=kResultOk) return 7;
 BusInfo inputInfo{},outputInfo{};
 if(component->getBusInfo(kAudio,kInput,0,inputInfo)!=kResultOk || component->getBusInfo(kAudio,kOutput,0,outputInfo)!=kResultOk ||
    inputInfo.channelCount!=2 || outputInfo.channelCount!=2) return 8;
 if(component->activateBus(kAudio,kInput,0,true)!=kResultOk || component->activateBus(kAudio,kOutput,0,true)!=kResultOk) return 9;
 ProcessSetup setup{kOffline,kSample32,512,48000.0};
 if(processor->setupProcessing(setup)!=kResultOk || component->setActive(true)!=kResultOk) return 10;
 guard.active=true;
 auto result=processor->setProcessing(true);
 if(result!=kResultOk && result!=kNotImplemented) return 11;
 guard.processing=true;
 const uint32_t latency=processor->getLatencySamples();
 // Bound extra offline rendering to ten seconds at 48 kHz.
 if(latency>480000) return 22;
 constexpr std::array<char,8> magic={'N','R','S','V','3',2,0,0};
 if(!write_exact(magic.data(),magic.size()) || !write_exact(&latency,sizeof(latency))) return 12;
 std::array<float,1024> interleaved{};
 std::array<float,512> left{},right{},outLeft{},outRight{};
 Sample32* inputs[]={left.data(),right.data()};
 Sample32* outputs[]={outLeft.data(),outRight.data()};
 AudioBusBuffers in{},out{};
 in.numChannels=out.numChannels=2;in.channelBuffers32=inputs;out.channelBuffers32=outputs;
 ProcessData block{};block.processMode=kOffline;block.symbolicSampleSize=kSample32;
 block.numInputs=block.numOutputs=1;block.inputs=&in;block.outputs=&out;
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
  if(processor->getLatencySamples()!=latency) return 23;
  if(processor->process(block)!=kResultOk) return 16;
  if(processor->getLatencySamples()!=latency) return 23;
  for(uint32_t i=0;i<count;++i) {
   if(!std::isfinite(outLeft[i]) || !std::isfinite(outRight[i])) return 17;
   interleaved[i*2]=outLeft[i];interleaved[i*2+1]=outRight[i];
  }
  if(!write_exact(&count,sizeof(count)) || !write_exact(interleaved.data(),count*2*sizeof(float))) return 18;
 }
}
