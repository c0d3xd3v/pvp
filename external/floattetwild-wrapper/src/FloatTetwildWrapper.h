#ifndef FTETWILDWRAPPER_H
#define FTETWILDWRAPPER_H

#include <functional>
#include <stdexcept>
#include <string>
#include <vector>
#include <Eigen/Dense>

#ifdef FLOAT_TETWILD_USE_FLOAT
typedef float Scalar;
#else
typedef double Scalar;
#endif

namespace GEO { class Mesh; }
namespace floatTetWild { class Mesh; class AABBWrapper; }

class FTetWildWrapperImpl; // Pimpl

class FTetWildWrapper {
private:
    FTetWildWrapperImpl* impl;

public:
    EIGEN_MAKE_ALIGNED_OPERATOR_NEW
    FTetWildWrapper(double stop_energy = 10.0, double ideal_edge_length_rel = 0.05, double eps_rel = 0.001);
    ~FTetWildWrapper();

    // Progress reporting. During the optimization loop, max_energy carries the
    // current worst tet quality and v_num/t_num the current vertex / tet
    // counts; outside the loop they are NaN / -1.
    using ProgressCallback = std::function<void(const std::string& stage, int it, int total,
                                                double max_energy, int v_num, int t_num)>;

    // Thrown out of tetrahedralize() when a cancel request is seen at the
    // next progress tick. fTetWild / TBB stacks are not exception-safe, so
    // some internal buffers may leak — acceptable for user-triggered abort,
    // and still vastly better than killing the thread mid-work.
    class Cancelled : public std::runtime_error {
    public:
        Cancelled() : std::runtime_error("fTetWild cancelled") {}
    };

    // tags: one per triangle (empty = all 0). fTetWild uses 0 for "no tag",
    // so callers that want to tell surfaces apart afterwards use tags >= 1.
    void loadMeshGeometry(const Eigen::MatrixXd &nodes, const Eigen::MatrixXi &tris,
                          const Eigen::VectorXi &tags = Eigen::VectorXi());
    void tetrahedralize();
    void save(const std::string &path);
    void getSurfaceIndices(Eigen::MatrixXi &tris, Eigen::MatrixXi &tets, Eigen::MatrixXd &nodes);
    void setProgressCallback(ProgressCallback cb);

    // Background mesh sizing field: a tet mesh (V n×3, T m×4) with the target
    // edge length per vertex, in the same coordinates as the input. Points
    // outside the background mesh keep the global edge length. Applied by
    // fTetWild after the main optimization. Call before loadMeshGeometry.
    void setSizingField(const Eigen::MatrixXd &V, const Eigen::MatrixXi &T,
                        const Eigen::VectorXd &values);
    // Keep the tets outside the input surface (whole fTetWild box).
    void setDisableFiltering(bool disable);
    // Skip fTetWild's input surface simplification.
    void setSkipSimplify(bool skip);
    // Iteration limit of the main optimization (fTetWild default 80).
    void setMaxIterations(int max_its);
    // Collapse/swap/smooth passes over the kept tets after filtering, until
    // the worst energy is below stop_energy. The boundary of the kept mesh
    // stays fixed. 0 = off.
    void setPostPasses(int passes);
    // How the last tetrahedralize() went.
    struct RunStats {
        // Why the main optimization stopped: "stop_energy" (target reached),
        // "stalled" (no improvement over the last iterations, fTetWild stops
        // then regardless of max iterations), "max_its", "stop_p"; empty
        // before a run
        std::string stop_reason;
        int iterations = 0;
        int max_iterations = 0;
        double stop_energy = 0;
        double max_energy = 0;          // worst tet of fTetWild's whole box after optimization
        double kept_max_energy = 0;     // worst tet of the result (after filtering)
    };
    RunStats getRunStats() const;
    // Faces of the tracked input surface with this tag, as indices into the
    // nodes returned by the last getSurfaceIndices call (each face once).
    Eigen::MatrixXi getTaggedFaces(int tag);
    // Thread-safe. Causes the next emit_progress inside tetrahedralize() to
    // throw Cancelled; harmless if nothing is running.
    void requestCancel();
};

#endif // FTETWILDWRAPPER_H
